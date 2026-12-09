#ifndef MERGE_HPP
#define MERGE_HPP

#include <string>
#include <vector>

// Merge scatter-gather search responses from the shards.
//
// `raw_responses` holds one serialised shard response per shard that was
// queried (an empty string marks a transport failure). Results are
// deduplicated by id (keeping the highest score -- with replication factor 2
// every chunk lives on two shards), sorted by score descending and truncated
// to `top_k`.
//
// `expected_shards` is the total number of shards holding the corpus,
// including any that were not queried because they are unhealthy.
// `replication` is how many shards hold each chunk. A chunk can be missing
// only if all of its replicas failed, so `partial` is true only when at
// least `replication` shards failed to answer with status "ok".
//
// Returns the serialised router response. Shared by the TCP router and the
// router Lambda so both expose identical search semantics.
std::string merge_search_results(const std::vector<std::string>& raw_responses,
                                 size_t top_k,
                                 size_t expected_shards,
                                 size_t replication = 1);

#endif
