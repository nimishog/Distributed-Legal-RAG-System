#include "snapshot.hpp"
#include <cstring>
#include <fstream>
#include <stdexcept>

namespace {

constexpr char MAGIC[4] = {'R', 'A', 'G', 'S'};
// Guard rails so a corrupt header cannot trigger a huge allocation.
constexpr uint32_t MAX_DIM = 8192;
constexpr uint64_t MAX_COUNT = 50'000'000ULL;
constexpr uint32_t MAX_ROW_BYTES = 64U * 1024U * 1024U;

static_assert(sizeof(float) == 4, "snapshot format requires 32-bit floats");

bool host_is_little_endian() {
    const uint16_t probe = 1;
    unsigned char first = 0;
    std::memcpy(&first, &probe, 1);
    return first == 1;
}

template <typename T>
void write_le(std::ostream& out, T value) {
    unsigned char bytes[sizeof(T)];
    for (size_t i = 0; i < sizeof(T); ++i) {
        bytes[i] = static_cast<unsigned char>((static_cast<uint64_t>(value) >> (8 * i)) & 0xFF);
    }
    out.write(reinterpret_cast<const char*>(bytes), sizeof(T));
}

template <typename T>
T read_le(std::istream& in) {
    unsigned char bytes[sizeof(T)];
    in.read(reinterpret_cast<char*>(bytes), sizeof(T));
    if (!in) throw std::runtime_error("snapshot truncated (header)");
    uint64_t value = 0;
    for (size_t i = 0; i < sizeof(T); ++i) {
        value |= static_cast<uint64_t>(bytes[i]) << (8 * i);
    }
    return static_cast<T>(value);
}

}  // namespace

void write_snapshot(std::ostream& out, const Snapshot& snapshot) {
    if (!host_is_little_endian()) {
        throw std::runtime_error("snapshot writer requires a little-endian host");
    }
    if (snapshot.dim == 0 && !snapshot.rows.empty()) {
        throw std::runtime_error("snapshot dim must be > 0");
    }
    if (snapshot.vectors.size() != snapshot.rows.size() * snapshot.dim) {
        throw std::runtime_error("snapshot vectors size does not match rows * dim");
    }

    out.write(MAGIC, sizeof(MAGIC));
    write_le<uint32_t>(out, SNAPSHOT_VERSION);
    write_le<uint32_t>(out, snapshot.dim);
    write_le<uint64_t>(out, static_cast<uint64_t>(snapshot.rows.size()));
    if (!snapshot.vectors.empty()) {
        out.write(reinterpret_cast<const char*>(snapshot.vectors.data()),
                  static_cast<std::streamsize>(snapshot.vectors.size() * sizeof(float)));
    }
    for (const auto& row : snapshot.rows) {
        const std::string payload =
            nlohmann::json{{"id", row.id}, {"text", row.text}, {"metadata", row.metadata}}.dump();
        if (payload.size() > MAX_ROW_BYTES) {
            throw std::runtime_error("snapshot row too large: " + row.id);
        }
        write_le<uint32_t>(out, static_cast<uint32_t>(payload.size()));
        out.write(payload.data(), static_cast<std::streamsize>(payload.size()));
    }
    if (!out) throw std::runtime_error("snapshot write failed");
}

Snapshot read_snapshot(std::istream& in) {
    if (!host_is_little_endian()) {
        throw std::runtime_error("snapshot reader requires a little-endian host");
    }
    char magic[4] = {};
    in.read(magic, sizeof(magic));
    if (!in || std::memcmp(magic, MAGIC, sizeof(MAGIC)) != 0) {
        throw std::runtime_error("not a snapshot file (bad magic)");
    }
    const auto version = read_le<uint32_t>(in);
    if (version != SNAPSHOT_VERSION) {
        throw std::runtime_error("unsupported snapshot version " + std::to_string(version));
    }

    Snapshot snapshot;
    snapshot.dim = read_le<uint32_t>(in);
    const auto count = read_le<uint64_t>(in);
    if (snapshot.dim > MAX_DIM || count > MAX_COUNT || (count > 0 && snapshot.dim == 0)) {
        throw std::runtime_error("snapshot header out of range");
    }

    snapshot.vectors.resize(static_cast<size_t>(count) * snapshot.dim);
    if (!snapshot.vectors.empty()) {
        in.read(reinterpret_cast<char*>(snapshot.vectors.data()),
                static_cast<std::streamsize>(snapshot.vectors.size() * sizeof(float)));
        if (!in) throw std::runtime_error("snapshot truncated (vectors)");
    }

    snapshot.rows.reserve(static_cast<size_t>(count));
    std::string buffer;
    for (uint64_t i = 0; i < count; ++i) {
        const auto len = read_le<uint32_t>(in);
        if (len > MAX_ROW_BYTES) throw std::runtime_error("snapshot row length out of range");
        buffer.resize(len);
        if (len > 0) {
            in.read(&buffer[0], len);
            if (!in) throw std::runtime_error("snapshot truncated (rows)");
        }
        const auto j = nlohmann::json::parse(buffer);
        SnapshotRow row;
        row.id = j.at("id").get<std::string>();
        row.text = j.value("text", "");
        row.metadata = j.value("metadata", nlohmann::json::object());
        snapshot.rows.push_back(std::move(row));
    }
    return snapshot;
}

Snapshot read_snapshot_file(const std::string& path) {
    std::ifstream in(path, std::ios::binary);
    if (!in) throw std::runtime_error("cannot open snapshot: " + path);
    return read_snapshot(in);
}

void write_snapshot_file(const std::string& path, const Snapshot& snapshot) {
    std::ofstream out(path, std::ios::binary | std::ios::trunc);
    if (!out) throw std::runtime_error("cannot create snapshot: " + path);
    write_snapshot(out, snapshot);
    out.flush();
    if (!out) throw std::runtime_error("snapshot write failed: " + path);
}
