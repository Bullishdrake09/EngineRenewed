// Opal-35B-A3B-GQ, text inference directly from a read-only Basalt v2 archive.
// One session per process. State is retained only for an exact token prefix.
#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <filesystem>
#include <iomanip>
#include <iostream>
#include <numeric>
#include <random>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>
#include "weights.hpp"
#include <memory>
#include "opencl.hpp"
#ifdef _MSC_VER
#include <intrin.h>
#endif
using Vec=std::vector<float>;
using Ids=std::vector<int>;
using std::string;

constexpr int D=2048, H=4*D, VOC=248320, LIMIT=262144;
static float dot(const float *a,const float *b,int n){
    float sums[8]={};
    for(int i=0;i<n;i+=8)
        for(int j=0;j<8;++j) sums[j]+=a[i+j]*b[i+j];
    return std::accumulate(sums,sums+8,0.f);
}
static float sigmoid(float v){return 1.f/(1.f+std::exp(-v));}
static float silu(float v){return v*sigmoid(v);}
static void norm(float *x,const float *w,int n){
    const float r=1.f/std::sqrt(dot(x,x,n)/n+1e-6f);
    for(int i=0;i<n;++i)x[i]*=r*w[i];
}
static void rope(float *x,int pos){
    static const auto inv=[](){
        std::array<float,32> a{};
        for(int i=0;i<32;++i)a[i]=1.f/std::pow(1e7f,i/32.f);
        return a;
    }();
    for(int i=0;i<32;++i){
        float a=pos*inv[i],c=std::cos(a),s=std::sin(a),v=x[i];
        x[i]=v*c-x[i+32]*s;
        x[i+32]=v*s+x[i+32]*c;
    }
}
static Ids top(const Vec &v,int n){
    Ids idx(v.size());
    std::iota(idx.begin(),idx.end(),0);
    std::partial_sort(idx.begin(),idx.begin()+n,idx.end(),[&](int a,int b){
        return v[a]==v[b] ? a<b : v[a]>v[b];
    });
    idx.resize(n);
    return idx;
}
static Vec probabilities(const Vec &v,const Ids &idx,float t=1.f){
    Vec p;
    for(int i:idx)p.push_back(std::exp((v[i]-v[idx[0]])/t));
    float total=std::accumulate(p.begin(),p.end(),0.f);
    for(auto &x:p)x/=total;
    return p;
}
// GENERATE extends the original GEN protocol. Penalties follow Basalt's
// configurable window (default 64 tokens), including the end of the prompt. No request
// changes model weights, activations or the model's recurrent state transitions.
struct Sampling {
    float temperature=0;
    int top_k=20;
    float top_p=.95f, min_p=0;
    int64_t seed=-1;
    float repetition=1, frequency=0, presence=0;
    int penalty_last_n=64;

    bool valid() const {
        return std::isfinite(temperature) && temperature>=0 && top_k>=-1 &&
               top_p>0 && top_p<=1 && min_p>=0 && min_p<=1 &&
               seed>=-1 && seed<=4294967295LL && repetition>0 &&
               std::isfinite(repetition) && std::isfinite(frequency) && std::isfinite(presence) &&
               penalty_last_n>=0 && penalty_last_n<=4096;
    }
    int sample(Vec &logits,const Ids &history,std::mt19937 &rng) const {
        if(repetition!=1 || frequency!=0 || presence!=0){
            const auto begin=history.end()-std::min<size_t>(size_t(penalty_last_n),history.size());
            Ids window(begin,history.end());
            std::sort(window.begin(),window.end());
            for(auto i=window.begin();i!=window.end();){
                auto j=std::upper_bound(i,window.end(),*i);
                auto &v=logits[*i];
                v=v<0 ? v*repetition : v/repetition;
                v-=float(j-i)*frequency+presence;
                if(!std::isfinite(v))throw std::runtime_error("invalid sampling penalty");
                i=j;
            }
        }
        if(temperature<=0 || top_k==1)
            return int(std::max_element(logits.begin(),logits.end())-logits.begin());
        auto idx=top(logits,top_k<=0 ? VOC : std::min(top_k,VOC));
        auto p=probabilities(logits,idx,temperature);
        const float cutoff=p.front()*min_p;
        float sum=0;
        for(auto &v:p){
            if((top_p<1 && sum>=top_p) || v<cutoff)v=0;
            sum+=v;
        }
        return idx[std::discrete_distribution<int>(p.begin(),p.end())(rng)];
    }
};
struct Layer {
    Vec conv, state, keys, values, index, tail;
};
struct Session {
    Weights &w;
    std::unique_ptr<Gpu> gpu;
    Ids history;
    std::array<Layer,40> layers;
    Vec ple_history;
    explicit Session(Weights &weights):w(weights){}
    Vec mul(const string &name,const Vec &x,int rows,int e=-1){
        Vec y(rows);
        if(e<0 && gpu && gpu->mul(w,name,x.data(),y.data(),rows,int(x.size())))return y;
        w.mul(name,x.data(),y.data(),e);
        return y;
    }
    void stream_norm(Vec &x,const string &name){
        auto scale=w.get(name);
        for(int i=0;i<H;i+=D)norm(&x[i],&scale[i],D);
    }
    Vec mix(const Vec &hidden,const string &prefix,float *inject=nullptr){
        Vec x(hidden), y(D);
        stream_norm(x,prefix+"norm.weight");
        auto down=mul(prefix+"down.weight",x,256);
        for(float &v:down)v=silu(v*.25f);
        auto up=mul(prefix+"up.weight",down,H);
        for(int i=0;i<H;++i)y[i%D]+=sigmoid(up[i])*x[i]*.25f;
        if(inject){
            w.mul(prefix+"inject.weight",x.data(),inject);
            for(int i=0;i<4;++i)inject[i]=2.f*sigmoid(inject[i]*.25f);
        }
        return y;
    }
    static void add(Vec &hidden,const Vec &y,const float *inject){
        for(int i=0;i<H;++i)hidden[i]+=inject[i/D]*y[i%D];
    }
    // Causal four-tap convolution. The PLE convolution uses dilation three.
    static void convolve(Vec &x,Vec &ring,const Vec &taps,int pos,int dilation){
        int size=dilation*4;
        if(ring.empty())ring.resize(size*H);
        std::copy(x.begin(),x.end(),ring.begin()+(pos%size)*H);
        const float *rows[4];
        for(int j=0;j<4;++j)rows[j]=ring.data()+((pos+(j+1)*dilation)%size)*H;
        for(int i=0;i<H;++i){
            float v=0;
            for(int j=0;j<4;++j)v+=taps[i*4+j]*rows[j][i];
            x[i]=silu(v);
        }
    }
    void ple(Vec &hidden,int tok,int pos){
        constexpr uint64_t sizes[]={10000019,10000079,10000103,10000121,10000139,10000141,10000169,10000189,
            10000223,10000229,10000247,10000253,10000261,10000271,10000303,10000339};
        int prev=pos ? history[pos-1]:248044;
        int older=pos>1 && prev!=248044 ? history[pos-2]:248044;
        uint64_t mixed=tok*23703573157769ULL ^ prev*20109073645365ULL;
        Vec emb(D);
        int start=0;
        for(int i=0;i<16;++i){
            if(i==8)mixed^=older*8052911324071ULL;
            w.row("ple_table",int(start+mixed%sizes[i]),&emb[i*128]);
            start+=int(sizes[i]);
        }
        auto k=mul("blk.1.ple_key.weight",emb,H);
        auto v=mul("blk.1.ple_value.weight",emb,D);
        Vec q(hidden),g(H);
        stream_norm(k,"blk.1.ple_norm_key.weight");
        stream_norm(q,"blk.1.ple_norm_query.weight");
        for(int i=0;i<H;i+=D){
            float a=dot(&k[i],&q[i],D)/std::sqrt(float(D));
            float gate=sigmoid(a==0 ? 0.f : std::copysign(std::sqrt(std::max(std::abs(a),1e-6f)),a));
            for(int j=0;j<D;++j)g[i+j]=gate*v[j];
        }
        for(int i=0;i<H;++i)hidden[i]+=g[i];
        stream_norm(g,"blk.1.ple_norm_conv.weight");
        convolve(g,ple_history,w.get("blk.1.ple_conv1d.weight"),pos,3);
        for(int i=0;i<H;++i)hidden[i]+=g[i];
    }
    Vec gdn(const Vec &x,Layer &layer,const string &p,int pos){
        auto qkv=mul(p+"attn_qkv.weight",x,H);
        auto z=mul(p+"attn_gate.weight",x,4096);
        auto alpha=mul(p+"ssm_alpha.weight",x,32);
        auto beta=mul(p+"ssm_beta.weight",x,32);
        auto A=w.get(p+"ssm_a"), dt=w.get(p+"ssm_dt.bias"), scale=w.get(p+"ssm_norm.weight");
        convolve(qkv,layer.conv,w.get(p+"ssm_conv1d.weight"),pos,1);
        for(int j=0;j<4096;j+=128){
            float *a=&qkv[j];
            float r=1.f/std::sqrt(dot(a,a,128)+1e-6f);
            if(j<2048)r/=std::sqrt(128.f);
            for(int i=0;i<128;++i)a[i]*=r;
        }
        if(layer.state.empty())layer.state.resize(32*128*128);
        Vec out(4096);
        #pragma omp parallel for schedule(static)
        for(int h=0;h<32;++h){
            const float *q=&qkv[(h%16)*128], *k=q+2048, *v=&qkv[4096+h*128];
            float *mem=&layer.state[h*128*128], *y=&out[h*128];
            float a=alpha[h]+dt[h], b=sigmoid(beta[h]);
            float decay=std::exp(A[h]*(a>20?a:std::log1p(std::exp(a))));
            float delta[128]={};
            for(int i=0;i<128;++i){
                float *row=mem+i*128;
                for(int j=0;j<128;++j){
                    row[j]*=decay;
                    delta[j]+=row[j]*k[i];
                }
            }
            for(int j=0;j<128;++j)delta[j]=(v[j]-delta[j])*b;
            for(int i=0;i<128;++i){
                float *row=mem+i*128;
                for(int j=0;j<128;++j){
                    row[j]+=k[i]*delta[j];
                    y[j]+=row[j]*q[i];
                }
            }
            norm(y,scale.data(),128);
            for(int j=0;j<128;++j)y[j]*=sigmoid(z[h*128+j]);
        }
        return mul(p+"ssm_out.weight",out,D);
    }
    Ids indexer(const Vec &x,Layer &layer,const string &p,int pos){
        Vec raw=mul(p+"indexer.k_proj.weight",x,128);
        if(pos%4==0)layer.tail.assign(128,0);
        for(int i=0;i<128;++i)layer.tail[i]+=.25f*raw[i];
        if(pos%4==3){
            norm(layer.tail.data(),w.get(p+"indexer.k_norm.weight").data(),128);
            rope(layer.tail.data(),pos-3);
            layer.index.insert(layer.index.end(),layer.tail.begin(),layer.tail.end());
        }
        int groups=(pos+1)/4;
        if(groups<=512){
            Ids idx(pos+1);
            std::iota(idx.begin(),idx.end(),0);
            return idx;
        }
        auto q=mul(p+"indexer.q_proj.weight",x,512);
        auto scale=w.get(p+"indexer.q_norm.weight");
        for(int i=0;i<512;i+=128){
            norm(&q[i],scale.data(),128);
            rope(&q[i],pos);
        }
        Vec scores(groups);
        #pragma omp parallel for schedule(static)
        for(int g=0;g<groups;++g){
            float s=0;
            for(int j=0;j<512;j+=128)s+=std::max(0.f,dot(&q[j],&layer.index[g*128],128));
            scores[g]=s;
        }
        auto best=top(scores,512);
        std::sort(best.begin(),best.end());
        Ids idx;
        for(int g:best)for(int j=0;j<4;++j)idx.push_back(4*g+j);
        for(int j=groups*4;j<=pos;++j)idx.push_back(j);
        return idx;
    }
    Vec attention(const Vec &x,Layer &layer,const string &p,int pos){
        auto q=mul(p+"attn_q.weight",x,H);
        auto k=mul(p+"attn_k.weight",x,512);
        auto v=mul(p+"attn_v.weight",x,512);
        auto qs=w.get(p+"attn_q_norm.weight"),ks=w.get(p+"attn_k_norm.weight");
        for(int i=0;i<512;i+=256){
            norm(&k[i],ks.data(),256);
            rope(&k[i],pos);
        }
        layer.keys.insert(layer.keys.end(),k.begin(),k.end());
        layer.values.insert(layer.values.end(),v.begin(),v.end());
        auto idx=indexer(x,layer,p,pos);
        Vec out(4096);
        #pragma omp parallel for schedule(static)
        for(int h=0;h<16;++h){
            float *query=&q[h*512], *y=&out[h*256];
            norm(query,qs.data(),256);
            rope(query,pos);
            int off=h/8*256;
            Vec logits(idx.size());
            for(size_t t=0;t<idx.size();++t)
                logits[t]=dot(query,&layer.keys[idx[t]*512+off],256)/16.f;
            float m=*std::max_element(logits.begin(),logits.end()), sum=0;
            for(auto &s:logits)sum+=(s=std::exp(s-m));
            for(size_t t=0;t<idx.size();++t){
                float a=logits[t]/sum;
                const float *row=&layer.values[idx[t]*512+off];
                for(int j=0;j<256;++j)y[j]+=a*row[j];
            }
            for(int j=0;j<256;++j)y[j]*=sigmoid(query[256+j]);
        }
        return mul(p+"attn_output.weight",out,D);
    }
    Vec expert(const Vec &x,const string &p,int e){
        string suffix=e<0?"_shexp.weight":"_exps.weight";
        auto gate=mul(p+"gate"+suffix,x,512,e);
        auto up=mul(p+"up"+suffix,x,512,e);
        for(int j=0;j<512;++j)up[j]*=silu(gate[j]);
        return mul(p+"down"+suffix,up,D,e);
    }
    Vec moe(const Vec &x,const string &p){
        auto scores=mul(p+"gate_inp.weight",x,256);
        auto chosen=top(scores,8);
        auto probs=probabilities(scores,chosen);
        float a=sigmoid(mul(p+"gate_inp_shexp.weight",x,1)[0]);
        auto y=expert(x,p,-1);
        std::array<Vec,8> parts;
        #pragma omp parallel for schedule(static)
        for(int i=0;i<8;++i)parts[i]=expert(x,p,chosen[i]);
        for(int j=0;j<D;++j){
            float s=0;
            for(int i=0;i<8;++i)s+=parts[i][j]*probs[i];
            y[j]=s+a*y[j];
        }
        return y;
    }
    Vec step(int token,bool predict){
        int pos=int(history.size());
        Vec hidden(H);
        w.row("token_embd.weight",token,hidden.data());
        for(int j=D;j<H;j+=D)std::copy_n(hidden.begin(),D,hidden.begin()+j);
        for(int i=0;i<40;++i){
            auto &layer=layers[i];
            string p="blk."+std::to_string(i)+".";
            if(i==1)ple(hidden,token,pos);
            float inject[4];
            Vec x=mix(hidden,p+"hc_attn_",inject);
            auto y=i%4==3 ? attention(x,layer,p,pos):gdn(x,layer,p,pos);
            add(hidden,y,inject);
            x=mix(hidden,p+"hc_ffn_",inject);
            add(hidden,moe(x,p+"ffn_"),inject);
        }
        history.push_back(token);
        if(!predict)return {};
        auto logits=mul("output.weight",mix(hidden,"output_hc_"),VOC);
        if(!std::isfinite(logits[0]))throw std::runtime_error("invalid logits");
        return logits;
    }
    // A changed prefix invalidates both the recurrent state and all KV caches.
    void reset(){history.clear(); layers={}; ple_history.clear();}
    void run(const Ids &tokens,int count,const Sampling &sampling,bool score){
        static std::mt19937 random_engine(std::random_device{}());
        std::mt19937 seeded_engine(static_cast<uint32_t>(sampling.seed));
        auto &rng=sampling.seed<0 ? random_engine : seeded_engine;
        if(score || history.size()>=tokens.size() || !std::equal(history.begin(),history.end(),tokens.begin()))reset();
        Vec logits;
        std::cout<<"CACHE "<<history.size()<<std::endl;
        for(size_t i=history.size();i<tokens.size();++i){
            logits=step(tokens[i],score || i+1==tokens.size());
            if(score && i+1<tokens.size()){
                int t=int(std::max_element(logits.begin(),logits.end())-logits.begin());
                double total=0;
                for(auto v:logits)total+=std::exp(double(v-logits[t]));
                std::cout<<"S "<<i<<" "<<t<<" "<<std::setprecision(9)
                    <<logits[tokens[i+1]]-logits[t]-std::log(total)<<" "<<-std::log(total)<<std::endl;
            }else std::cout<<"P "<<i+1<<" "<<tokens.size()<<std::endl;
        }
        if(!score)for(int i=0;i<count && history.size()<LIMIT;++i){
            const int token=sampling.sample(logits,history,rng);
            if(token==248044 || token==248046){
                std::cout<<"END stop"<<std::endl;
                return;
            }
            std::cout<<"T "<<token<<std::endl;
            if(i+1<count)logits=step(token,true);
        }
        std::cout<<"END length"<<std::endl;
    }
};
#ifdef _WIN32
int wmain(int argc,wchar_t **argv){
#else
int main(int argc,char **argv){
#endif
    try{
        if(argc<2)return 2;
        std::filesystem::path model(argv[1]);
        if(model=="--devices"){Gpu::list();return 0;}
#ifdef _MSC_VER
        if(model=="--fast-check"){
            int r[4];
            __cpuid(r,0);
            if(r[0]<7)return 1;
            __cpuidex(r,1,0);
            constexpr int required=(1<<12)|(1<<27)|(1<<28)|(1<<29);
            if((r[2]&required)!=required || (_xgetbv(0)&6)!=6)return 1;
            __cpuidex(r,7,0);
            return (r[1]&(1<<5)) ? 0:1;
        }
#endif
        Weights weights(model);
        Session session(weights);
        if(argc>2)session.gpu=std::make_unique<Gpu>(std::stoi(std::filesystem::path(argv[2]).string()));
        std::cout<<"READY"<<std::endl;
        string line;
        while(std::getline(std::cin,line)){
            if(line=="QUIT")break;
            if(line=="RESET"){session.reset();continue;}
            std::istringstream parser(line);
            int count=0,tok;
            Sampling sampling;
            string op;
            parser>>op>>count>>sampling.temperature;
            if(op=="GENERATE"){
                parser>>sampling.top_k>>sampling.top_p>>sampling.min_p>>sampling.seed
                      >>sampling.repetition>>sampling.frequency>>sampling.presence>>sampling.penalty_last_n;
                if(!parser || !sampling.valid()){
                    std::cout<<"ERROR sampling"<<std::endl;
                    continue;
                }
            }
            Ids ids;
            bool valid=bool(parser);
            while(valid && (parser>>std::ws) && !parser.eof()){
                if(!(parser>>tok) || tok<0 || tok>=VOC || ids.size()>=LIMIT){
                    valid=false;
                    break;
                }
                ids.push_back(tok);
            }
            if(!valid || (op!="GEN" && op!="GENERATE" && op!="SCORE") ||
                    ids.empty() || count<0 || ids.size()>=LIMIT){
                std::cout<<"ERROR context"<<std::endl;
                continue;
            }
            session.run(ids,count,sampling,op=="SCORE");
        }
    }catch(const std::exception &e){
        std::cerr<<e.what()<<std::endl;
        return 1;
    }
    return 0;
}

