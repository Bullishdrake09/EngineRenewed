// CPU reader for the Opal GQ Basalt v2 artifact. All model accesses use a
// read-only file mapping. Only requested embedding rows and routed experts
// are faulted in. The on-disk quantization is decoded directly inside GEMV.
#pragma once
#include <cmath>
#include <cstdint>
#include <cstring>
#include <filesystem>
#include <limits>
#include <stdexcept>
#include <string>
#include <string_view>
#include <unordered_map>
#include <vector>

#if defined(_OPENMP)
#include <omp.h>
#endif
#if defined(__AVX2__) && (defined(_MSC_VER) || (defined(__FMA__) && defined(__F16C__)))
#define KRYONIX_AVX2 1
#include <immintrin.h>
#endif
#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>
#else
#include <fcntl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>
#endif

namespace kryonix_weights {
static_assert(sizeof(void*) == 8 && sizeof(float) == 4 && std::numeric_limits<float>::is_iec559,
              "Requires 64-bit addressing and IEEE-754 binary32");

enum class Kind { F32, F16, BF16, Q8_0, Q4_G64 };
struct Tensor {
    const char* name;
    Kind kind;
    int cols, rows;
    uint64_t offset;
    int expert_stride;

    size_t row_bytes() const {
        switch (kind) {
            case Kind::F32: return cols * 4;
            case Kind::Q8_0: return (cols / 32) * 34;
            case Kind::Q4_G64: return (cols / 128) * 68;
            default: return cols * 2;
        }
    }
};

#include "weights_index.inc"

class Mapping {
public:
    const uint8_t* data = nullptr;
    explicit Mapping(const std::filesystem::path& path) {
        const uint16_t endian = 1;
        if (*reinterpret_cast<const uint8_t*>(&endian) != 1)
            throw std::runtime_error("The model requires a little-endian CPU");
#ifdef _WIN32
        HANDLE file = CreateFileW(path.c_str(), GENERIC_READ, FILE_SHARE_READ, nullptr,
                                  OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
        if (file == INVALID_HANDLE_VALUE)
            throw std::runtime_error("Cannot open model for reading (Windows " + std::to_string(GetLastError()) + ")");
        LARGE_INTEGER size{};
        if (!GetFileSizeEx(file, &size) || size.QuadPart != static_cast<LONGLONG>(model_bytes)) {
            CloseHandle(file);
            throw std::runtime_error("Wrong model file size");
        }
        HANDLE view = CreateFileMappingW(file, nullptr, PAGE_READONLY, 0, 0, nullptr);
        CloseHandle(file);
        if (view) {
            data = static_cast<const uint8_t*>(MapViewOfFile(view, FILE_MAP_READ, 0, 0, 0));
            CloseHandle(view);
        }
#else
        int fd = ::open(path.c_str(), O_RDONLY | O_CLOEXEC);
        if (fd < 0) throw std::runtime_error("Cannot open model for reading");
        struct stat st{};
        if (::fstat(fd, &st) != 0 || !S_ISREG(st.st_mode) || st.st_size != static_cast<off_t>(model_bytes)) {
            ::close(fd);
            throw std::runtime_error("Wrong model file size");
        }
        auto addr = ::mmap(nullptr, model_bytes, PROT_READ, MAP_PRIVATE, fd, 0);
        ::close(fd);
        if (addr != MAP_FAILED) data = static_cast<const uint8_t*>(addr);
#endif
        if (!data) throw std::runtime_error("Cannot map the model read-only");
    }

    ~Mapping() {
#ifdef _WIN32
        UnmapViewOfFile(data);
#else
        ::munmap(const_cast<uint8_t*>(data), model_bytes);
#endif
    }

    Mapping(const Mapping&) = delete;
    Mapping& operator=(const Mapping&) = delete;
};

template<typename T>
inline T load(const uint8_t* p) {
    T v;
    std::memcpy(&v, p, sizeof(v));
    return v;
}

inline float from_bits(uint32_t bits) {
    float v;
    std::memcpy(&v, &bits, sizeof(v));
    return v;
}

inline float bf16(uint16_t code) {
    return from_bits(uint32_t(code) << 16);
}

// BF16(code * scale), round-to-nearest-even, matches the native qf32 kernels.
// This is the original model's weight value. Inputs and accumulators stay FP32.
inline uint16_t bf16_bits(float x) {
    uint32_t bits;
    std::memcpy(&bits, &x, sizeof(bits));
    return uint16_t((bits + 0x7fffu + ((bits >> 16) & 1u)) >> 16);
}

inline float half(uint16_t code) {
#ifdef KRYONIX_AVX2
    return _mm_cvtss_f32(_mm_cvtph_ps(_mm_cvtsi32_si128(code)));
#else
    uint32_t sign = uint32_t(code & 0x8000) << 16;
    uint32_t exp = code >> 10 & 31, frac = code & 1023;
    if (exp == 0) return float(frac) * (sign ? -0x1p-24f : 0x1p-24f);
    return from_bits(sign | ((exp == 31 ? 255u : exp + 112) << 23) | (frac << 13));
#endif
}

// Tiny embedding scales are encoded as -scale * 2^16 to keep them exact.
inline float q8_scale(const uint8_t* p) {
    float d = half(load<uint16_t>(p));
    return d < 0 ? d * -0x1p-16f : d;
}

inline float element(Kind kind, const uint8_t* p, int i) {
    switch (kind) {
        case Kind::F32: return load<float>(p + i * 4);
        case Kind::F16: return half(load<uint16_t>(p + i * 2));
        case Kind::BF16: return bf16(load<uint16_t>(p + i * 2));
        case Kind::Q8_0: {
            p += 34 * (i / 32);
            return bf16(bf16_bits(q8_scale(p) * load<int8_t>(p + 2 + i % 32)));
        }
        case Kind::Q4_G64: {
            p += 68 * (i / 128);
            float d = bf16(load<uint16_t>(p + 2 * ((i / 64) % 2)));
            int pair = p[4 + (i % 128) / 32 * 16 + i % 16];
            int code = (i & 16) ? pair >> 4 : pair & 15;
            return bf16(bf16_bits(d * ((code ^ 8) - 8)));
        }
    }
    return 0;
}

#ifdef KRYONIX_AVX2
inline float reduce(__m256 a, __m256 b, __m256 c, __m256 d) {
    __m256 v = _mm256_add_ps(_mm256_add_ps(a, b), _mm256_add_ps(c, d));
    __m128 s = _mm_add_ps(_mm256_castps256_ps128(v), _mm256_extractf128_ps(v, 1));
    s = _mm_add_ps(s, _mm_movehl_ps(s, s));
    return _mm_cvtss_f32(_mm_add_ss(s, _mm_shuffle_ps(s, s, 0x55)));
}

inline __m256 widen_bf16(__m128i v) {
    return _mm256_castsi256_ps(_mm256_slli_epi32(_mm256_cvtepu16_epi32(v), 16));
}

inline __m256 q8_weights(const uint8_t* p, __m256 scale) {
    __m128i bytes = _mm_loadl_epi64(reinterpret_cast<const __m128i*>(p));
    __m256 v = _mm256_mul_ps(_mm256_cvtepi32_ps(_mm256_cvtepi8_epi32(bytes)), scale);
    __m256i bits = _mm256_castps_si256(v);
    __m256i tie = _mm256_and_si256(_mm256_srli_epi32(bits, 16), _mm256_set1_epi32(1));
    __m256i bump = _mm256_add_epi32(tie, _mm256_set1_epi32(0x7fff));
    return _mm256_castsi256_ps(_mm256_and_si256(_mm256_add_epi32(bits, bump), _mm256_set1_epi32(-65536)));
}

// Lookup tables are indexed by *scale bits*. Each entry contains the two
// byte planes of the 16 possible decoded BF16 values. Two byte shuffles and
// an interleave recover 16 weights. No model-specific cache is written.
struct alignas(32) Lookup {
    uint8_t lo[16], hi[16];
};
struct Tables {
    Lookup table[65536];
    Tables() {
        for (int s = 0; s < 65536; ++s) {
            float scale = (s & 0x7f80) == 0x7f80 ? 0.f : bf16(uint16_t(s));
            for (int code = 0; code < 16; ++code) {
                uint16_t v = bf16_bits(scale * ((code ^ 8) - 8));
                table[s].lo[code] = uint8_t(v);
                table[s].hi[code] = uint8_t(v >> 8);
            }
        }
    }
};

inline const Lookup* lookup() {
    static const Tables tables;
    return tables.table;
}

inline void q4_group16(__m128i codes, __m128i lo, __m128i hi,
                       const float* x, __m256& a, __m256& b) {
    auto l = _mm_shuffle_epi8(lo, codes);
    auto h = _mm_shuffle_epi8(hi, codes);
    a = _mm256_fmadd_ps(widen_bf16(_mm_unpacklo_epi8(l, h)), _mm256_loadu_ps(x), a);
    b = _mm256_fmadd_ps(widen_bf16(_mm_unpackhi_epi8(l, h)), _mm256_loadu_ps(x + 8), b);
}

inline float dot_q4(const uint8_t* p, const float* x, int n) {
    const Lookup* table = lookup();
    __m256 a = _mm256_setzero_ps(), b = a, c = a, d = a;
    for (int i = 0; i < n; i += 128, p += 68) {
        for (int g = 0; g < 2; ++g) {
            const auto& t = table[load<uint16_t>(p + g * 2)];
            auto lo = _mm_load_si128(reinterpret_cast<const __m128i*>(t.lo));
            auto hi = _mm_load_si128(reinterpret_cast<const __m128i*>(t.hi));
            for (int chunk = 0; chunk < 2; ++chunk) {
                auto q = _mm_loadu_si128(reinterpret_cast<const __m128i*>(p + 4 + 32 * g + 16 * chunk));
                auto mask = _mm_set1_epi8(15);
                const float* in = x + i + 64 * g + 32 * chunk;
                q4_group16(_mm_and_si128(q, mask), lo, hi, in, a, b);
                q4_group16(_mm_and_si128(_mm_srli_epi16(q, 4), mask), lo, hi, in + 16, c, d);
            }
        }
    }
    return reduce(a, b, c, d);
}

inline float dot_q8(const uint8_t* p, const float* x, int n) {
    __m256 a = _mm256_setzero_ps(), b = a, c = a, d = a;
    for (int i = 0; i < n; i += 32, p += 34) {
        __m256 scale = _mm256_set1_ps(q8_scale(p));
        a = _mm256_fmadd_ps(q8_weights(p + 2, scale), _mm256_loadu_ps(x + i), a);
        b = _mm256_fmadd_ps(q8_weights(p + 10, scale), _mm256_loadu_ps(x + i + 8), b);
        c = _mm256_fmadd_ps(q8_weights(p + 18, scale), _mm256_loadu_ps(x + i + 16), c);
        d = _mm256_fmadd_ps(q8_weights(p + 26, scale), _mm256_loadu_ps(x + i + 24), d);
    }
    return reduce(a, b, c, d);
}

inline __m256 bf16_8(const uint8_t* p) {
    return widen_bf16(_mm_loadu_si128(reinterpret_cast<const __m128i*>(p)));
}

inline float dot_bf16(const uint8_t* p, const float* x, int n) {
    __m256 a = _mm256_setzero_ps(), b = a, c = a, d = a;
    for (int i = 0; i < n; i += 32, p += 64) {
        a = _mm256_fmadd_ps(bf16_8(p), _mm256_loadu_ps(x + i), a);
        b = _mm256_fmadd_ps(bf16_8(p + 16), _mm256_loadu_ps(x + i + 8), b);
        c = _mm256_fmadd_ps(bf16_8(p + 32), _mm256_loadu_ps(x + i + 16), c);
        d = _mm256_fmadd_ps(bf16_8(p + 48), _mm256_loadu_ps(x + i + 24), d);
    }
    return reduce(a, b, c, d);
}
#endif

inline float dot(Kind kind, const uint8_t* p, const float* x, int n) {
#ifdef KRYONIX_AVX2
    if (kind == Kind::Q4_G64) return dot_q4(p, x, n);
    if (kind == Kind::Q8_0) return dot_q8(p, x, n);
    if (kind == Kind::BF16 && n % 32 == 0) return dot_bf16(p, x, n);
#endif
    float sum = 0;
    for (int i = 0; i < n; ++i) sum += x[i] * element(kind, p, i);
    return sum;
}
}  // namespace kryonix_weights

class Weights {
    using Tensor = kryonix_weights::Tensor;
    kryonix_weights::Mapping file_;
    std::unordered_map<std::string_view, const Tensor*> index_;

    const Tensor& find(std::string_view name) const {
        auto it = index_.find(name);
        if (it == index_.end()) throw std::invalid_argument("Unknown tensor: " + std::string(name));
        return *it->second;
    }

public:
    explicit Weights(const std::filesystem::path& path) : file_(path) {
        using namespace kryonix_weights;
        if (std::memcmp(file_.data, directory, sizeof(directory)))
            throw std::runtime_error("Model directory differs from Opal-35B-A3B-GQ.kryonix");
        for (const auto& t : tensors) index_.emplace(t.name, &t);
        index_.emplace("ple_table", &find("per_layer_token_embd.weight"));
    }

    const unsigned char* raw(const std::string& name) const {
        const auto& t = find(name);
        if (t.expert_stride) throw std::invalid_argument("Expert matrix requires an expert ID");
        return file_.data + t.offset;
    }

    void mul(std::string_view name, const float* input, float* output, int expert = -1) const {
        const auto& t = find(name);
        if ((t.expert_stride && (expert < 0 || expert >= 256)) || (!t.expert_stride && expert != -1))
            throw std::out_of_range("Bad expert ID for " + std::string(name));
        const auto* base = file_.data + t.offset + t.expert_stride * expert;
        const size_t stride = t.row_bytes();
        const int rows = t.rows;
        auto compute = [&](int r) {
            output[r] = kryonix_weights::dot(t.kind, base + stride * r, input, t.cols);
        };
#ifdef _OPENMP
        if (size_t(rows) * t.cols >= 65536 && !omp_in_parallel()) {
#pragma omp parallel for schedule(static)
            for (int r = 0; r < rows; ++r) compute(r);
            return;
        }
#endif
        for (int r = 0; r < rows; ++r) compute(r);
    }

    void row(std::string_view name, int index, float* output) const {
        const auto& t = find(name);
        if (index < 0 || index >= t.rows || t.expert_stride)
            throw std::out_of_range("Bad row index for " + std::string(name));
        const auto* p = file_.data + t.offset + t.row_bytes() * index;
        for (int i = 0; i < t.cols; ++i)
            output[i] = kryonix_weights::element(t.kind, p, i);
    }

    std::vector<float> get(std::string_view name) const {
        const auto& t = find(name);
        size_t count = size_t(t.rows) * t.cols;
        if (t.expert_stride || count > 32768)
            throw std::invalid_argument("Use mul or row for " + std::string(name));
        std::vector<float> values(count);
        for (int r = 0; r < t.rows; ++r) row(name, r, values.data() + r * t.cols);
        return values;
    }
};

