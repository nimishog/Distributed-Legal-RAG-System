#include "merge.hpp"
#include <gtest/gtest.h>
#include <nlohmann/json.hpp>

using json = nlohmann::json;

namespace {
std::string shard(std::initializer_list<std::pair<const char*, double>> items) {
    json results = json::array();
    for (const auto& [id, score] : items) {
        results.push_back({{"id", id}, {"text", std::string("t-") + id}, {"score", score}, {"metadata", json::object()}});
    }
    return json{{"status", "ok"}, {"results", results}}.dump();
}
}  // namespace

TEST(MergeTest, DedupesKeepsHighestScoreAndSorts) {
    const auto out = json::parse(merge_search_results(
        {shard({{"a", 0.5}, {"b", 0.9}}), shard({{"a", 0.7}, {"c", 0.1}})}, 10, 2));
    ASSERT_EQ(out["status"], "ok");
    ASSERT_EQ(out["results"].size(), 3u);
    EXPECT_EQ(out["results"][0]["id"], "b");
    EXPECT_EQ(out["results"][1]["id"], "a");
    EXPECT_DOUBLE_EQ(out["results"][1]["score"].get<double>(), 0.7);
    EXPECT_EQ(out["partial"], false);
    EXPECT_EQ(out["search_results_count"], 3);
}

TEST(MergeTest, TruncatesToTopK) {
    const auto out = json::parse(merge_search_results({shard({{"a", 0.1}, {"b", 0.2}, {"c", 0.3}})}, 2, 1));
    ASSERT_EQ(out["results"].size(), 2u);
    EXPECT_EQ(out["results"][0]["id"], "c");
}

TEST(MergeTest, PartialWhenAShardFails) {
    const auto out = json::parse(merge_search_results(
        {shard({{"a", 0.5}}), "", R"({"status":"error","code":"INTERNAL"})"}, 5, 3));
    EXPECT_EQ(out["status"], "ok");
    EXPECT_EQ(out["partial"], true);
    EXPECT_EQ(out["results"].size(), 1u);
}

TEST(MergeTest, OneFailureWithReplicationTwoIsComplete) {
    const auto out = json::parse(merge_search_results({shard({{"a", 0.5}}), "", shard({{"b", 0.4}})}, 5, 3, 2));
    EXPECT_EQ(out["partial"], false);
}

TEST(MergeTest, TwoFailuresWithReplicationTwoIsPartial) {
    const auto out = json::parse(merge_search_results({shard({{"a", 0.5}}), "", "not json"}, 5, 3, 2));
    EXPECT_EQ(out["partial"], true);
}

TEST(MergeTest, UnqueriedShardsCountAsFailed) {
    // 3 shards on the ring but only 1 healthy and queried: 2 failures >= RF 2.
    const auto out = json::parse(merge_search_results({shard({{"a", 0.5}})}, 5, 3, 2));
    EXPECT_EQ(out["partial"], true);
}

TEST(MergeTest, ErrorWhenAllShardsFail) {
    const auto out = json::parse(merge_search_results({"", "not json", R"({"status":"error"})"}, 5, 3));
    EXPECT_EQ(out["status"], "error");
    EXPECT_EQ(out["code"], "UPSTREAM_FAILED");
}

TEST(MergeTest, TiesAreDeterministic) {
    const auto a = merge_search_results({shard({{"z", 0.5}, {"y", 0.5}}), shard({{"x", 0.5}})}, 3, 2);
    const auto b = merge_search_results({shard({{"x", 0.5}}), shard({{"y", 0.5}, {"z", 0.5}})}, 3, 2);
    EXPECT_EQ(json::parse(a)["results"], json::parse(b)["results"]);
}
