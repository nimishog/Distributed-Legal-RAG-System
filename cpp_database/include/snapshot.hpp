#ifndef SNAPSHOT_HPP
#define SNAPSHOT_HPP

#include <cstdint>
#include <istream>
#include <ostream>
#include <string>
#include <vector>
#include <nlohmann/json.hpp>

// Binary shard snapshot used by the serverless shard Lambdas.
//
// Layout (all integers little-endian):
//   char[4]   magic = "RAGS"
//   uint32    version = 1
//   uint32    dim
//   uint64    count
//   float32   vectors[count * dim]
//   repeated count times:
//     uint32  row_len
//     char    row_json[row_len]     // {"id":...,"text":...,"metadata":{...}}
//
// Vectors come first so the loader can read them with one contiguous read.

struct SnapshotRow {
    std::string id;
    std::string text;
    nlohmann::json metadata = nlohmann::json::object();
};

struct Snapshot {
    uint32_t dim = 0;
    std::vector<float> vectors;   // count * dim, row-major
    std::vector<SnapshotRow> rows;

    size_t count() const { return rows.size(); }
};

constexpr uint32_t SNAPSHOT_VERSION = 1;

// Throws std::runtime_error on inconsistent input or I/O failure.
void write_snapshot(std::ostream& out, const Snapshot& snapshot);

// Throws std::runtime_error on bad magic/version, truncation or malformed rows.
Snapshot read_snapshot(std::istream& in);

Snapshot read_snapshot_file(const std::string& path);
void write_snapshot_file(const std::string& path, const Snapshot& snapshot);

#endif
