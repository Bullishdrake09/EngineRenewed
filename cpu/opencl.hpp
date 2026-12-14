// Optional OpenCL 1.2 acceleration. A missing loader or an empty platform
// list never prevents CPU use. No vendor headers or SDK are required.
#pragma once
#include "weights.hpp"
#include <algorithm>
#include <charconv>
#include <cstdlib>
#include <iostream>
#include <memory>
#include <utility>
#ifndef _WIN32
#include <dlfcn.h>
#endif

namespace kryonix_cl {
// Only the 64-bit OpenCL C ABI subset used by this file.
using I = int32_t;
using U = uint32_t;
using Bits = uint64_t;
using Handle = void*;
using ContextCallback = void (*)(const char*, const void*, size_t, void*);
using ProgramCallback = void (*)(Handle, void*);
constexpr size_t MiB = 1u << 20;
constexpr Bits GPU = 1u << 2, read_only = 1u << 2, write_only = 1u << 1, copy_host = 1u << 5;
constexpr U max_group = 0x1004, max_alloc = 0x1010, total_mem = 0x101f;
constexpr U available = 0x1027, compiler = 0x1028, device_name = 0x102b, little_endian = 0x1026;

inline void check(I result, const char* operation) {
    if (result != 0)
        throw std::runtime_error(std::string("OpenCL ") + operation + " failed (" + std::to_string(result) + ")");
}

class Api {
#ifdef _WIN32
    HMODULE library = LoadLibraryExW(L"OpenCL.dll", nullptr, LOAD_LIBRARY_SEARCH_SYSTEM32);
#else
    void* library = dlopen("libOpenCL.so.1", RTLD_LOCAL | RTLD_NOW);
#endif
    template<class P> P symbol(const char* name) {
        if (!library) return nullptr;
#ifdef _WIN32
        auto address = GetProcAddress(library, name);
#else
        auto address = dlsym(library, name);
#endif
        if (!address) throw std::runtime_error(std::string("Missing OpenCL symbol ") + name);
        P fn;
        static_assert(sizeof(fn) == sizeof(address));
        std::memcpy(&fn, &address, sizeof(fn));
        return fn;
    }

public:
    bool loaded() const { return library != nullptr; }
    Api() = default;
    Api(const Api&) = delete;
    ~Api() {
#ifdef _WIN32
        if (library) FreeLibrary(library);
#else
        if (library) dlclose(library);
#endif
    }

#define KRYONIX_CL(type, name, ...) type (*name)(__VA_ARGS__) = symbol<decltype(name)>("cl" #name)
    KRYONIX_CL(I, GetPlatformIDs, U, Handle*, U*);
    KRYONIX_CL(I, GetDeviceIDs, Handle, Bits, U, Handle*, U*);
    KRYONIX_CL(I, GetDeviceInfo, Handle, U, size_t, void*, size_t*);
    KRYONIX_CL(Handle, CreateContext, const intptr_t*, U, const Handle*, ContextCallback, void*, I*);
    KRYONIX_CL(Handle, CreateCommandQueue, Handle, Handle, Bits, I*);
    KRYONIX_CL(Handle, CreateBuffer, Handle, Bits, size_t, void*, I*);
    KRYONIX_CL(Handle, CreateProgramWithSource, Handle, U, const char**, const size_t*, I*);
    KRYONIX_CL(I, BuildProgram, Handle, U, const Handle*, const char*, ProgramCallback, void*);
    KRYONIX_CL(I, GetProgramBuildInfo, Handle, Handle, U, size_t, void*, size_t*);
    KRYONIX_CL(Handle, CreateKernel, Handle, const char*, I*);
    KRYONIX_CL(I, GetKernelWorkGroupInfo, Handle, Handle, U, size_t, void*, size_t*);
    KRYONIX_CL(I, SetKernelArg, Handle, U, size_t, const void*);
    KRYONIX_CL(I, EnqueueWriteBuffer, Handle, Handle, U, size_t, size_t, const void*, U, const Handle*, Handle*);
    KRYONIX_CL(I, EnqueueReadBuffer, Handle, Handle, U, size_t, size_t, void*, U, const Handle*, Handle*);
    KRYONIX_CL(I, EnqueueNDRangeKernel, Handle, Handle, U, const size_t*, const size_t*, const size_t*, U,
                const Handle*, Handle*);
    KRYONIX_CL(I, Finish, Handle);
    KRYONIX_CL(I, ReleaseMemObject, Handle);
    KRYONIX_CL(I, ReleaseKernel, Handle);
    KRYONIX_CL(I, ReleaseProgram, Handle);
    KRYONIX_CL(I, ReleaseCommandQueue, Handle);
    KRYONIX_CL(I, ReleaseContext, Handle);
#undef KRYONIX_CL

    template<class T> T info(Handle id, U key) const {
        T x{};
        check(GetDeviceInfo(id, key, sizeof(T), &x, nullptr), "device info");
        return x;
    }

    struct Device {
        Handle platform, id;
        std::string name;
        size_t bytes, max_buffer;
    };
    std::vector<Device> devices() const {
        std::vector<Device> result;
        U np = 0;
        if (!loaded() || GetPlatformIDs(0, nullptr, &np) || !np) return result;
        std::vector<Handle> platforms(np);
        check(GetPlatformIDs(np, platforms.data(), nullptr), "platform enumeration");
        for (auto platform : platforms) {
            U nd = 0;
            if (GetDeviceIDs(platform, GPU, 0, nullptr, &nd) || !nd) continue;
            std::vector<Handle> devices(nd);
            if (GetDeviceIDs(platform, GPU, nd, devices.data(), nullptr)) continue;
            for (Handle id : devices) {
                try {
                    if (!info<U>(id, available) || !info<U>(id, compiler)
                            || !info<U>(id, little_endian) || info<size_t>(id, max_group) < 32)
                        continue;
                    char name[512]{};
                    check(GetDeviceInfo(id, device_name, sizeof(name) - 1, name, nullptr), "device name");
                    for (char& ch : name) if (ch > 0 && ch < 32) ch = ' ';
                    auto bytes = info<Bits>(id, total_mem), capacity = info<Bits>(id, max_alloc);
                    if (bytes >= 64 * MiB && capacity >= MiB)
                        result.push_back({platform, id, name, bytes, capacity});
                } catch (const std::runtime_error&) {
                    // Ignore a broken ICD device without hiding other platforms.
                }
            }
        }
        return result;
    }
};

inline const Api& api() {
    static const Api instance;
    return instance;
}

using Object = std::unique_ptr<void, I (*)(Handle)>;
inline Object take(Handle handle, I (*release)(Handle), I status, const char* reason) {
    check(status, reason);
    if (!handle) throw std::runtime_error(std::string("OpenCL null handle for ") + reason);
    return Object(handle, release);
}

// One logical set of 32 lanes per row with deterministic tree reduction. Quantized
// weights decode to the model's original BF16 with ties to even. FP32
// activations and FP32 fma are used for every multiply-accumulate.
inline constexpr const char* source = R"CLC(
inline float4 round_weight(float4 x) {
    uint4 b = as_uint4(x);
    return as_float4((b + 0x7fffu + ((b >> 16) & 1u)) & 0xffff0000u);
}
inline float acc4(float acc, float4 w, float4 x) {
    acc = fma(w.s0, x.s0, acc);
    acc = fma(w.s1, x.s1, acc);
    acc = fma(w.s2, x.s2, acc);
    return fma(w.s3, x.s3, acc);
}
inline void store_result(__local float* tmp, float sum, __global float* out, int start) {
    int t = get_local_id(0);
    tmp[t] = sum;
    for (int d = 16; d > 0; d >>= 1) {
        barrier(CLK_LOCAL_MEM_FENCE);
        if ((t & 31) < d) tmp[t] += tmp[t+d];
    }
    if ((t & 31) == 0) out[start + get_global_id(0)/32] = tmp[t];
}
__kernel void mat_bf16(__global const ushort* w, __global const float* x,
                       __global float* out, int n, int start) {
    __local float tmp[128];
    float sum = 0.f;
    w += (get_global_id(0)/32) * n;
    #pragma unroll 4
    for (int j = (get_local_id(0)&31) * 4; j < n; j += 128) {
        float4 v = as_float4(convert_uint4(vload4(0, w + j)) << 16);
        sum = acc4(sum, v, vload4(0, x + j));
    }
    store_result(tmp, sum, out, start);
}
__kernel void mat_q8(__global const uchar* w, __global const float* x,
                     __global float* out, int n, int start, __global const float* scales) {
    __local float tmp[128];
    float sum = 0.f;
    w += (get_global_id(0)/32) * ((n/32)*34);
    #pragma unroll 4
    for (int j = (get_local_id(0)&31) * 4; j < n; j += 128) {
        __global const uchar* blk = w + (j/32)*34;
        float d = scales[*(__global const ushort*)blk];
        char4 codes = as_char4(vload4(0, blk + 2 + (j & 31)));
        sum = acc4(sum, round_weight(convert_float4(codes) * d), vload4(0, x + j));
    }
    store_result(tmp, sum, out, start);
}
__kernel void mat_q4(__global const uchar* w, __global const float* x,
                     __global float* out, int n, int start) {
    __local float tmp[128];
    float sum = 0.f;
    // The only offloaded Q4 matrix is the 2048-column output head.
    w += (get_global_id(0)/32) * (16*68);
    #pragma unroll 4
    for (int word = get_local_id(0)&31; word < 2048/8; word += 32) {
        __global const uchar* blk = w + (word / 16) * 68;
        int idx = word & 15;
        float scale = as_float((uint)((__global const ushort*)blk)[idx/8] << 16);
        uint packed = ((__global const uint*)blk)[1+idx];
        int4 q = convert_int4(((uint4)packed >> (uint4)(0,8,16,24)) & 255u);
        int4 lo = ((q & 15)^8)-8, hi = ((q >> 4)^8)-8;
        int j = (word / 4)*32 + 4*(word & 3);
        sum = acc4(sum, round_weight(convert_float4(lo)*scale), vload4(0, x + j));
        sum = acc4(sum, round_weight(convert_float4(hi)*scale), vload4(0, x + j + 16));
    }
    store_result(tmp, sum, out, start);
}
)CLC";
}  // namespace kryonix_cl

class Gpu {
    using Api = kryonix_cl::Api;
    using Obj = kryonix_cl::Object;
    using I = kryonix_cl::I;
    using U = kryonix_cl::U;
    using Handle = kryonix_cl::Handle;
    using Kind = kryonix_weights::Kind;
    using Tensor = kryonix_weights::Tensor;
    struct Part {
        Obj buffer;
        int offset, rows;
    };
    struct Matrix {
        const Tensor* tensor;
        std::vector<Part> parts;
    };

    const Api& cl = kryonix_cl::api();
    Obj context{nullptr,cl.ReleaseContext}, queue{nullptr,cl.ReleaseCommandQueue};
    Obj program{nullptr,cl.ReleaseProgram};
    Obj bf16{nullptr,cl.ReleaseKernel}, q8{nullptr,cl.ReleaseKernel}, q4{nullptr,cl.ReleaseKernel};
    Obj input{nullptr,cl.ReleaseMemObject}, output{nullptr,cl.ReleaseMemObject}, scales{nullptr,cl.ReleaseMemObject};
    std::unordered_map<std::string_view, Matrix> plan;
    size_t max_part = 0, group_size = 128;

    Obj allocate(size_t n, kryonix_cl::Bits flags, const void* src = nullptr) const {
        I status = 0;
        auto raw = cl.CreateBuffer(context.get(), flags | (src ? kryonix_cl::copy_host : 0), n,
                                   const_cast<void*>(src), &status);
        return kryonix_cl::take(raw, cl.ReleaseMemObject, status, "buffer allocation");
    }

    void compile(Handle id) {
        using namespace kryonix_cl;
        I status = 0;
        const char* text = source;
        auto p = cl.CreateProgramWithSource(context.get(), 1, &text, nullptr, &status);
        program = take(p, cl.ReleaseProgram, status, "program");
        status = cl.BuildProgram(p, 1, &id, nullptr, nullptr, nullptr);
        if (status) {
            size_t n = 0;
            cl.GetProgramBuildInfo(p, id, 0x1183, 0, nullptr, &n);
            std::vector<char> log(n + 1);
            if (n) cl.GetProgramBuildInfo(p, id, 0x1183, n, log.data(), nullptr);
            throw std::runtime_error("OpenCL program build (" + std::to_string(status) + "): " + log.data());
        }
        auto kernel = [&](const char* entry) {
            auto k = cl.CreateKernel(p, entry, &status);
            return take(k, cl.ReleaseKernel, status, entry);
        };
        bf16 = kernel("mat_bf16");
        q8 = kernel("mat_q8");
        q4 = kernel("mat_q4");
        for (auto k : {bf16.get(), q8.get(), q4.get()}) {
            size_t limit = 0;
            check(cl.GetKernelWorkGroupInfo(k, id, 0x11B0, sizeof(limit), &limit, nullptr), "work group size");
            if (limit < 32) throw std::runtime_error("OpenCL requires 32 lanes per row");
            while (group_size > limit) group_size /= 2;
        }
    }

    static size_t memory_budget(size_t device_bytes) {
        using namespace kryonix_cl;
        // An optional cap on buffers we allocate. Driver overhead and the
        // OpenCL context itself are managed by the graphics driver.
        const size_t automatic = device_bytes / 3 * 2;
#ifdef _MSC_VER
        char* value = nullptr;
        size_t length = 0;
        if (_dupenv_s(&value, &length, "RENEWED_GPU_MIB"))
            throw std::runtime_error("Cannot read RENEWED_GPU_MIB");
        std::unique_ptr<char, decltype(&std::free)> owned(value, &std::free);
#else
        const char* value = std::getenv("RENEWED_GPU_MIB");
#endif
        if (!value || !*value) return automatic;
        const auto* end = value + std::strlen(value);
        size_t mib = 0;
        auto parsed = std::from_chars(value, end, mib);
        if (parsed.ec != std::errc{} || parsed.ptr != end)
            throw std::invalid_argument("RENEWED_GPU_MIB must be a nonnegative integer");
        if (!mib || mib > automatic / MiB + 1) return automatic;
        constexpr size_t scratch = (65536 + 8192 + 248320) * sizeof(float);
        if (mib * MiB <= scratch) return 0;
        return std::min(automatic, mib * MiB - scratch);
    }

    void choose(size_t budget) {
        // Prefer matrices with the most bytes per dispatch. Keep enough
        // space for the desktop even when the device shares system RAM.
        std::vector<const Tensor*> candidates;
        for (const auto& t : kryonix_weights::tensors) {
            std::string_view name = t.name;
            if (t.expert_stride || t.rows > 248320 || t.cols > 8192
                    || name == "token_embd.weight" || (name.find("ffn_") != std::string_view::npos
                       && name.find("hc_ffn_") == std::string_view::npos))
                continue;
            if (t.kind == Kind::Q4_G64 && (name != "output.weight" || t.cols != 2048)) continue;
            if (t.kind != Kind::BF16 && t.kind != Kind::Q8_0 && t.kind != Kind::Q4_G64) continue;
            if (t.row_bytes() * t.rows >= 4 * kryonix_cl::MiB) candidates.push_back(&t);
        }
        auto bytes = [](const Tensor* t) { return t->row_bytes() * t->rows; };
        std::stable_sort(candidates.begin(), candidates.end(),
                         [&](auto a, auto b) { return bytes(a) > bytes(b); });
        for (auto t : candidates) {
            auto n = bytes(t);
            if (n > budget) continue;
            plan.emplace(t->name, Matrix{t, {}});
            budget -= n;
        }
    }

    template<class T> void arg(Handle k, U index, T value) const {
        kryonix_cl::check(cl.SetKernelArg(k, index, sizeof(value), &value), "kernel argument");
    }

public:
    static void list() {
        auto devices = kryonix_cl::api().devices();
        for (size_t i = 0; i < devices.size(); ++i)
            std::cout << i << '\t' << devices[i].bytes / kryonix_cl::MiB << '\t' << devices[i].name << '\n';
    }

    explicit Gpu(int deviceId) {
        using namespace kryonix_cl;
        auto devices = cl.devices();
        if (deviceId < 0 || size_t(deviceId) >= devices.size())
            throw std::runtime_error("OpenCL GPU unavailable");
        auto& d = devices[deviceId];
        choose(memory_budget(d.bytes));
        if (plan.empty()) return;   // cap too low for even one supported weight matrix
        I status = 0;
        intptr_t props[] = {0x1084, reinterpret_cast<intptr_t>(d.platform), 0};
        auto ctx = cl.CreateContext(props, 1, &d.id, nullptr, nullptr, &status);
        context = take(ctx, cl.ReleaseContext, status, "context");
        auto cq = cl.CreateCommandQueue(ctx, d.id, 0, &status);
        queue = take(cq, cl.ReleaseCommandQueue, status, "queue");
        compile(d.id);
        // Predecode the FP16 scale space once to remove any FP16 extension
        // requirement. Negative FP16 scales encode tiny nonnegative values.
        std::vector<float> table(65536);
        for (size_t i = 0; i < table.size(); ++i) {
            float f = kryonix_weights::half(uint16_t(i));
            table[i] = f < 0 ? f * -0x1p-16f : f;
        }
        scales = allocate(table.size() * sizeof(float), read_only, table.data());
        input = allocate(8192 * sizeof(float), read_only);
        output = allocate(248320 * sizeof(float), write_only);
        max_part = std::min(d.max_buffer, size_t(64 * MiB));
    }

    // One session owns the queue. The original matrix bytes are copied at
    // first use, then retained for subsequent tokens and conversations.
    bool mul(const Weights& w, const std::string& name, const float* x, float* y, int rows, int cols) {
        using namespace kryonix_cl;
        auto it = plan.find(name);
        if (it == plan.end()) return false;
        Matrix& m = it->second;
        auto& t = *m.tensor;
        if (rows != t.rows || cols != t.cols)
            throw std::invalid_argument("OpenCL shape mismatch in " + name);
        if (m.parts.empty()) {
            const auto* src = w.raw(name);
            const size_t stride = t.row_bytes();
            const int chunk = int(max_part / stride) & ~3;
            std::vector<Part> loaded;
            for (int off = 0; off < rows; off += chunk) {
                int count = std::min(chunk, rows - off);
                auto mem = allocate(stride * count, read_only, src + off * stride);
                loaded.push_back({std::move(mem), off, count});
            }
            m.parts = std::move(loaded);
        }
        auto k = t.kind == Kind::Q4_G64 ? q4.get() : t.kind == Kind::Q8_0 ? q8.get() : bf16.get();
        arg(k, 1, input.get());
        arg(k, 2, output.get());
        arg(k, 3, cols);
        if (t.kind == Kind::Q8_0) arg(k, 5, scales.get());
        check(cl.EnqueueWriteBuffer(queue.get(), input.get(), 0, 0, sizeof(float) * cols,
                                    x, 0, nullptr, nullptr), "input copy");
        try {
            for (const auto& part : m.parts) {
                arg(k, 0, part.buffer.get());
                arg(k, 4, part.offset);
                size_t local = group_size, global = 32 * part.rows;
                check(cl.EnqueueNDRangeKernel(queue.get(), k, 1, nullptr, &global, &local, 0, nullptr, nullptr),
                      "matrix product");
            }
            check(cl.EnqueueReadBuffer(queue.get(), output.get(), 1, 0, sizeof(float) * rows,
                                       y, 0, nullptr, nullptr), "output copy");
        } catch (...) {
            cl.Finish(queue.get());  // input x is still borrowed until the write completes
            throw;
        }
        return true;
    }
};

