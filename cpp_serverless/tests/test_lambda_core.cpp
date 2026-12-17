#include "lambda_core.hpp"
#include <atomic>
#include <chrono>
#include <gtest/gtest.h>
#include <map>
#include <set>
#include <mutex>
#include <thread>

using json = nlohmann::json;

namespace {

constexpr uint32_t DIM = 4;

std::unique_ptr<InMemoryStorage> storage_with(std::vector<std::pair<std::string, std::vector<float>>> rows) {
    Snapshot s;
    s.dim = DIM;
    for (auto& [id, vec] : rows) {
        s.rows.push_back({id, "text-" + id, json::object()});
        s.vectors.insert(s.vectors.end(), vec.begin(), vec.end());
    }
    return std::make_unique<InMemoryStorage>(std::move(s));
}

const std::string A = "00000000-0000-0000-0000-00000000000a";
const std::string B = "00000000-0000-0000-0000-00000000000b";
const std::string C = "00000000-0000-0000-0000-00000000000c";

// Three in-process shards with RF=2 style overlap: A on 0+1, B on 1+2, C on 2+0.
struct FakeCluster {
    std::map<std::string, std::unique_ptr<ShardService>> shards;
    std::set<std::string> down;
    std::atomic<int> calls{0};

    FakeCluster() {
        shards["s0"] = std::make_unique<ShardService>(storage_with({{A, {1, 0, 0, 0}}, {C, {0, 0, 1, 0}}}));
        shards["s1"] = std::make_unique<ShardService>(storage_with({{A, {1, 0, 0, 0}}, {B, {0, 1, 0, 0}}}));
        shards["s2"] = std::make_unique<ShardService>(storage_with({{B, {0, 1, 0, 0}}, {C, {0, 0, 1, 0}}}));
    }

    InvokeFn invoker() {
        return [this](const std::string& fn, const std::string& payload) -> std::optional<std::string> {
            calls++;
            if (down.count(fn)) return std::nullopt;
            return shards.at(fn)->handle(payload);
        };
    }
};

const std::vector<std::string> SHARDS = {"s0", "s1", "s2"};

std::string search(const std::vector<float>& q, int top_k) {
    return json{{"op", "search"}, {"embedding", q}, {"top_k", top_k}}.dump();
}

}  // namespace

TEST(RouteRequestTest, SearchFansOutAndDedupes) {
    FakeCluster cluster;
    const auto out = json::parse(route_request(search({1, 0.2f, 0.1f, 0}, 3), SHARDS, cluster.invoker()));
    ASSERT_EQ(out["status"], "ok");
    EXPECT_EQ(cluster.calls.load(), 3);
    ASSERT_EQ(out["results"].size(), 3u);  // A, B, C each once despite RF=2
    EXPECT_EQ(out["results"][0]["id"], A);
    EXPECT_EQ(out["partial"], false);
}

TEST(RouteRequestTest, OneShardDownStillReturnsFullCoverage) {
    FakeCluster cluster;
    cluster.down.insert("s1");
    const auto out = json::parse(route_request(search({1, 1, 1, 0}, 10), SHARDS, cluster.invoker()));
    ASSERT_EQ(out["status"], "ok");
    EXPECT_EQ(out["partial"], false);      // RF=2: one failure loses no chunk
    EXPECT_EQ(out["results"].size(), 3u);  // replication covers the missing shard
}

TEST(RouteRequestTest, TwoShardsDownIsPartial) {
    FakeCluster cluster;
    cluster.down = {"s0", "s1"};
    const auto out = json::parse(route_request(search({1, 1, 1, 0}, 10), SHARDS, cluster.invoker()));
    ASSERT_EQ(out["status"], "ok");
    EXPECT_EQ(out["partial"], true);
    EXPECT_EQ(out["results"].size(), 2u);  // A lived only on s0 and s1
}

TEST(RouteRequestTest, AllShardsDownIsUpstreamFailed) {
    FakeCluster cluster;
    cluster.down = {"s0", "s1", "s2"};
    const auto out = json::parse(route_request(search({1, 0, 0, 0}, 3), SHARDS, cluster.invoker()));
    EXPECT_EQ(out["code"], "UPSTREAM_FAILED");
}

TEST(RouteRequestTest, ShardsAreCalledInParallel) {
    std::atomic<int> in_flight{0}, peak{0};
    InvokeFn slow = [&](const std::string&, const std::string&) -> std::optional<std::string> {
        const int now = ++in_flight;
        int prev = peak.load();
        while (now > prev && !peak.compare_exchange_weak(prev, now)) {}
        std::this_thread::sleep_for(std::chrono::milliseconds(50));
        --in_flight;
        return std::string(R"({"status":"ok","results":[]})");
    };
    route_request(search({1, 0, 0, 0}, 1), SHARDS, slow);
    EXPECT_EQ(peak.load(), 3);
}

TEST(RouteRequestTest, HealthReportsPerShard) {
    FakeCluster cluster;
    cluster.down.insert("s2");
    const auto out = json::parse(route_request(R"({"op":"health"})", SHARDS, cluster.invoker()));
    EXPECT_EQ(out["healthy"], true);
    EXPECT_EQ(out["partial"], true);
    ASSERT_EQ(out["shards"].size(), 3u);
    EXPECT_EQ(out["shards"][2]["healthy"], false);
    EXPECT_EQ(out["shards"][0]["total_chunks"], 2);
}

TEST(RouteRequestTest, WritesAndBadInputRejected) {
    FakeCluster cluster;
    auto inv = cluster.invoker();
    EXPECT_EQ(json::parse(route_request(R"({"op":"insert"})", SHARDS, inv))["code"], "INVALID_ARG");
    EXPECT_EQ(json::parse(route_request(R"({"op":"delete","ids":[]})", SHARDS, inv))["code"], "INVALID_ARG");
    EXPECT_EQ(json::parse(route_request("nope", SHARDS, inv))["code"], "INVALID_ARG");
    EXPECT_EQ(json::parse(route_request(R"({"op":"search","top_k":3})", SHARDS, inv))["code"], "INVALID_ARG");
    EXPECT_EQ(json::parse(route_request(search({1, 0, 0, 0}, 0), SHARDS, inv))["code"], "INVALID_ARG");
    EXPECT_EQ(cluster.calls.load(), 0);  // nothing reached the shards
}

TEST(ShardServiceTest, LoadFailureIsExplicit) {
    ShardService broken(std::string("no such key"));
    EXPECT_FALSE(broken.ready());
    const auto out = json::parse(broken.handle(R"({"op":"health"})"));
    EXPECT_EQ(out["healthy"], false);
    EXPECT_NE(out["message"].get<std::string>().find("no such key"), std::string::npos);
}

// Merged topology: the same shards held in-process by LocalShards must give
// exactly what the fan-out router gives over its invoke transport.
LocalShards local_cluster(bool shard1_broken = false) {
    LocalShards shards;
    shards.add("0", std::make_unique<ShardService>(storage_with({{A, {1, 0, 0, 0}}, {C, {0, 0, 1, 0}}})));
    shards.add("1", shard1_broken ? std::make_unique<ShardService>(std::string("load failed"))
                                  : std::make_unique<ShardService>(storage_with({{A, {1, 0, 0, 0}}, {B, {0, 1, 0, 0}}})));
    shards.add("2", std::make_unique<ShardService>(storage_with({{B, {0, 1, 0, 0}}, {C, {0, 0, 1, 0}}})));
    return shards;
}

TEST(LocalShardsTest, MatchesFanOutRouter) {
    FakeCluster cluster;
    const LocalShards shards = local_cluster();
    EXPECT_EQ(shards.names(), (std::vector<std::string>{"local:0", "local:1", "local:2"}));
    for (const auto& q : {std::vector<float>{1, 0.2f, 0.1f, 0}, std::vector<float>{0, 1, 1, 0}}) {
        const auto remote = json::parse(route_request(search(q, 3), SHARDS, cluster.invoker()));
        const auto local = json::parse(route_request(search(q, 3), shards.names(), shards.invoker()));
        EXPECT_EQ(local["results"], remote["results"]);
        EXPECT_EQ(local["partial"], false);
    }
}

TEST(LocalShardsTest, BrokenShardIsCoveredByReplicas) {
    const LocalShards shards = local_cluster(/*shard1_broken=*/true);
    const auto out = json::parse(route_request(search({1, 1, 1, 0}, 10), shards.names(), shards.invoker()));
    ASSERT_EQ(out["status"], "ok");
    EXPECT_EQ(out["results"].size(), 3u);
    const auto health = json::parse(route_request(R"({"op":"health"})", shards.names(), shards.invoker()));
    EXPECT_EQ(health["partial"], true);
    EXPECT_EQ(health["shards"][1]["healthy"], false);
}

TEST(LocalShardsTest, UnknownNameFails) {
    const LocalShards shards = local_cluster();
    EXPECT_FALSE(shards.invoker()("local:9", R"({"op":"health"})").has_value());
}

TEST(SplitCsvTest, TrimsAndDropsEmpty) {
    EXPECT_EQ(split_csv(" a, b ,,c "), (std::vector<std::string>{"a", "b", "c"}));
    EXPECT_TRUE(split_csv("").empty());
}
