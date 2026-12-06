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
// to `top_k`. `partial` is true when fewer than `expected_shards` shards
// answered with status "ok".
//
// Returns the serialised router response. Shared by the TCP router and the
// router Lambda so both expose identical search semantics.
std::string merge_search_results(const std::vector<std::string>& raw_responses,
                                 size_t top_k,
                                 size_t expected_shards);

#endif
