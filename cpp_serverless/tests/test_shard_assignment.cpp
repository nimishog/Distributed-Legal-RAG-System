#include "hash_ring.hpp"
#include "shard_assignment.hpp"
#include <gtest/gtest.h>
#include <random>
#include <algorithm>
#include <set>

namespace {

std::vector<std::string> random_uuids(size_t n, uint32_t seed = 1) {
    std::mt19937_64 rng(seed);
    std::vector<std::string> ids;
    for (size_t i = 0; i < n; ++i) {
        char buf[40];
        const auto a = rng(), b = rng();
        std::snprintf(buf, sizeof(buf), "%08x-%04x-%04x-%04x-%012llx",
                      static_cast<unsigned>(a >> 32), static_cast<unsigned>(a & 0xFFFF),
                      static_cast<unsigned>((a >> 16) & 0xFFFF), static_cast<unsigned>(b & 0xFFFF),
                      static_cast<unsigned long long>(b >> 16) & 0xFFFFFFFFFFFFULL);
        ids.push_back(buf);
    }
    return ids;
}

}  // namespace

TEST(ShardAssignmentTest, EveryIdOnExactlyReplicationDistinctShards) {
    const auto ids = random_uuids(3000);
    const auto placement = assign_to_shards(ids, 3, 2);
    ASSERT_EQ(placement.size(), 3u);

    std::vector<std::set<size_t>> shards_of(ids.size());
    for (size_t shard = 0; shard < placement.size(); ++shard) {
        for (size_t row : placement[shard]) {
            EXPECT_TRUE(shards_of[row].insert(shard).second) << "row placed twice on one shard";
        }
    }
    for (size_t row = 0; row < ids.size(); ++row) {
        EXPECT_EQ(shards_of[row].size(), 2u) << ids[row];
    }
}

TEST(ShardAssignmentTest, ShardsHoldRoughlyTwoThirds) {
    const auto ids = random_uuids(6000);
    const auto placement = assign_to_shards(ids, 3, 2);
    for (const auto& shard : placement) {
        const double ratio = static_cast<double>(shard.size()) / ids.size();
        EXPECT_NEAR(ratio, 2.0 / 3.0, 0.08);
    }
}

TEST(ShardAssignmentTest, MatchesTheTcpRouterRing) {
    // The TCP router names its nodes "shard-<n>" with 50 virtual nodes; the
    // serverless placement must agree so both modes shard identically.
    HashRing ring(50);
    for (int i = 0; i < 3; ++i) ring.add_node("shard-" + std::to_string(i), "h", 1);

    const auto ids = random_uuids(500, 99);
    const auto placement = assign_to_shards(ids, 3, 2);
    for (size_t row = 0; row < ids.size(); ++row) {
        for (const auto& node : ring.get_nodes(ids[row], 2)) {
            const size_t shard = std::stoul(node.id.substr(6));
            const auto& rows = placement[shard];
            EXPECT_NE(std::find(rows.begin(), rows.end(), row), rows.end());
        }
    }
}

TEST(ShardAssignmentTest, DeterministicAcrossCalls) {
    const auto ids = random_uuids(200, 5);
    EXPECT_EQ(assign_to_shards(ids, 3, 2), assign_to_shards(ids, 3, 2));
}

TEST(ShardAssignmentTest, RejectsBadArguments) {
    EXPECT_THROW(assign_to_shards({}, 0, 1), std::invalid_argument);
    EXPECT_THROW(assign_to_shards({}, 3, 0), std::invalid_argument);
}
