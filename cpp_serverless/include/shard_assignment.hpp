#ifndef SHARD_ASSIGNMENT_HPP
#define SHARD_ASSIGNMENT_HPP

#include <string>
#include <vector>

// Name of shard `index` on the consistent-hash ring. Must match the node ids
// the TCP router assigns in cpp_router/src/main.cpp ("shard-0", "shard-1",
// ...) so the local stack and the serverless snapshots place every chunk on
// the same shards.
std::string shard_node_id(size_t index);

// Place every id on `replication` distinct shards (primary + replicas) using
// the router's HashRing (SHA-256, 50 virtual nodes per shard).
// Returns, per shard, the indices into `ids` stored on that shard.
std::vector<std::vector<size_t>> assign_to_shards(const std::vector<std::string>& ids,
                                                  size_t num_shards,
                                                  int replication);

#endif
