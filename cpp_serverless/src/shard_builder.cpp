// shard_builder: split an embedded corpus into consistent-hash shard snapshots.
//
//   shard_builder --input embedded_chunks.json --output-dir out
//                 [--shards 3] [--replication 2] [--version v1]
//
// Input: the JSON array written by data_ingestion/src/embedder.py, each item
// {"id": uuid, "text": str, "embedding": [float...], "metadata": {...}}.
// Output: out/shard-<n>.bin (see cpp_database/include/snapshot.hpp) and
// out/manifest.json describing the build.

#include "ops.hpp"
#include "shard_assignment.hpp"
#include "snapshot.hpp"
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <nlohmann/json.hpp>
#include <string>
#include <unordered_set>
#include <vector>

using json = nlohmann::json;

namespace {

struct Args {
    std::string input;
    std::string output_dir;
    size_t shards = 3;
    int replication = 2;
    std::string version = "unversioned";
};

[[noreturn]] void usage(const std::string& error) {
    std::cerr << "error: " << error << "\n"
              << "usage: shard_builder --input FILE --output-dir DIR "
                 "[--shards N] [--replication R] [--version V]\n";
    std::exit(2);
}

Args parse_args(int argc, char** argv) {
    Args args;
    for (int i = 1; i < argc; ++i) {
        const std::string flag = argv[i];
        auto value = [&]() -> std::string {
            if (i + 1 >= argc) usage("missing value for " + flag);
            return argv[++i];
        };
        if (flag == "--input") args.input = value();
        else if (flag == "--output-dir") args.output_dir = value();
        else if (flag == "--shards") args.shards = std::stoul(value());
        else if (flag == "--replication") args.replication = std::stoi(value());
        else if (flag == "--version") args.version = value();
        else usage("unknown flag " + flag);
    }
    if (args.input.empty() || args.output_dir.empty()) usage("--input and --output-dir are required");
    if (args.shards == 0) usage("--shards must be > 0");
    if (args.replication <= 0 || static_cast<size_t>(args.replication) > args.shards) {
        usage("--replication must be between 1 and --shards");
    }
    return args;
}

}  // namespace

int main(int argc, char** argv) {
    const Args args = parse_args(argc, argv);

    json corpus;
    try {
        std::ifstream in(args.input);
        if (!in) usage("cannot open " + args.input);
        corpus = json::parse(in);
    } catch (const std::exception& e) {
        std::cerr << "error: failed to parse " << args.input << ": " << e.what() << "\n";
        return 1;
    }
    if (!corpus.is_array() || corpus.empty()) {
        std::cerr << "error: input must be a non-empty JSON array\n";
        return 1;
    }

    // Validate and flatten.
    uint32_t dim = 0;
    std::vector<std::string> ids;
    std::vector<SnapshotRow> rows;
    std::vector<std::vector<float>> vectors;
    std::unordered_set<std::string> seen;
    size_t duplicates = 0;
    for (const auto& item : corpus) {
        const std::string id = item.value("id", "");
        if (!is_valid_uuid(id)) {
            std::cerr << "error: invalid chunk id '" << id << "'\n";
            return 1;
        }
        if (!seen.insert(id).second) {
            ++duplicates;  // identical chunk text => identical UUIDv5 id
            continue;
        }
        auto embedding = item.value("embedding", std::vector<float>{});
        if (embedding.empty()) {
            std::cerr << "error: chunk " << id << " has no embedding\n";
            return 1;
        }
        if (dim == 0) dim = static_cast<uint32_t>(embedding.size());
        if (embedding.size() != dim) {
            std::cerr << "error: chunk " << id << " has " << embedding.size()
                      << " dims, expected " << dim << "\n";
            return 1;
        }
        ids.push_back(id);
        rows.push_back({id, item.value("text", ""), item.value("metadata", json::object())});
        vectors.push_back(std::move(embedding));
    }

    const auto placement = assign_to_shards(ids, args.shards, args.replication);

    std::filesystem::create_directories(args.output_dir);
    json manifest = {{"version", args.version},
                     {"dim", dim},
                     {"replication", args.replication},
                     {"total_chunks", ids.size()},
                     {"duplicates_skipped", duplicates},
                     {"shards", json::array()}};

    for (size_t shard = 0; shard < args.shards; ++shard) {
        Snapshot snapshot;
        snapshot.dim = dim;
        snapshot.rows.reserve(placement[shard].size());
        snapshot.vectors.reserve(placement[shard].size() * dim);
        for (size_t row : placement[shard]) {
            snapshot.rows.push_back(rows[row]);
            snapshot.vectors.insert(snapshot.vectors.end(), vectors[row].begin(), vectors[row].end());
        }
        const std::string file = "shard-" + std::to_string(shard) + ".bin";
        write_snapshot_file((std::filesystem::path(args.output_dir) / file).string(), snapshot);
        manifest["shards"].push_back({{"shard_id", shard}, {"file", file}, {"chunks", snapshot.count()}});
        std::cout << file << ": " << snapshot.count() << " chunks\n";
    }

    std::ofstream(std::filesystem::path(args.output_dir) / "manifest.json") << manifest.dump(2) << "\n";
    std::cout << "built " << args.shards << " shards (replication " << args.replication << ") from "
              << ids.size() << " chunks, dim " << dim << ", version " << args.version << "\n";
    return 0;
}
