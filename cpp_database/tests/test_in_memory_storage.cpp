#include "in_memory_storage.hpp"
#include "ops.hpp"
#include "snapshot.hpp"
#include <gtest/gtest.h>
#include <algorithm>
#include <cmath>
#include <random>
#include <sstream>

using json = nlohmann::json;

namespace {

constexpr uint32_t DIM = 384;

std::string uid(int n) {
    char buf[64];
    std::snprintf(buf, sizeof(buf), "00000000-0000-0000-0000-%012d", n);
    return buf;
}

Snapshot random_snapshot(size_t count, uint32_t seed = 42) {
    std::mt19937 rng(seed);
    std::normal_distribution<float> dist(0.0f, 1.0f);
    Snapshot s;
    s.dim = DIM;
    s.vectors.resize(count * DIM);
    for (auto& v : s.vectors) v = dist(rng);
    for (size_t i = 0; i < count; ++i) {
        s.rows.push_back({uid(static_cast<int>(i)), "text " + std::to_string(i),
                          json{{"source", i % 2 ? "odd" : "even"}, {"n", i}}});
    }
    return s;
}

std::vector<float> row_vector(const Snapshot& s, size_t i) {
    return std::vector<float>(s.vectors.begin() + static_cast<std::ptrdiff_t>(i * s.dim),
                              s.vectors.begin() + static_cast<std::ptrdiff_t>((i + 1) * s.dim));
}

double cosine(const std::vector<float>& a, const std::vector<float>& b) {
    double dot = 0, na = 0, nb = 0;
    for (size_t i = 0; i < a.size(); ++i) {
        dot += double(a[i]) * b[i];
        na += double(a[i]) * a[i];
        nb += double(b[i]) * b[i];
    }
    return dot / (std::sqrt(na) * std::sqrt(nb));
}

}  // namespace

TEST(SnapshotTest, RoundTrip) {
    const Snapshot original = random_snapshot(25);
    std::stringstream buf(std::ios::in | std::ios::out | std::ios::binary);
    write_snapshot(buf, original);
    const Snapshot loaded = read_snapshot(buf);

    ASSERT_EQ(loaded.dim, original.dim);
    ASSERT_EQ(loaded.count(), original.count());
    EXPECT_EQ(loaded.vectors, original.vectors);
    for (size_t i = 0; i < original.count(); ++i) {
        EXPECT_EQ(loaded.rows[i].id, original.rows[i].id);
        EXPECT_EQ(loaded.rows[i].text, original.rows[i].text);
        EXPECT_EQ(loaded.rows[i].metadata, original.rows[i].metadata);
    }
}

TEST(SnapshotTest, EmptySnapshotRoundTrips) {
    Snapshot empty;
    empty.dim = DIM;
    std::stringstream buf(std::ios::in | std::ios::out | std::ios::binary);
    write_snapshot(buf, empty);
    EXPECT_EQ(read_snapshot(buf).count(), 0u);
}

TEST(SnapshotTest, RejectsBadMagicAndTruncation) {
    std::stringstream bad("XXXX garbage");
    EXPECT_THROW(read_snapshot(bad), std::runtime_error);

    std::stringstream buf(std::ios::in | std::ios::out | std::ios::binary);
    write_snapshot(buf, random_snapshot(3));
    std::string bytes = buf.str();
    std::stringstream truncated(bytes.substr(0, bytes.size() - 5));
    EXPECT_THROW(read_snapshot(truncated), std::runtime_error);
}

TEST(SnapshotTest, RejectsMismatchedVectorCount) {
    Snapshot s = random_snapshot(3);
    s.vectors.pop_back();
    std::stringstream buf;
    EXPECT_THROW(write_snapshot(buf, s), std::runtime_error);
}

TEST(InMemoryStorageTest, TopKMatchesBruteForceCosine) {
    const Snapshot snap = random_snapshot(500);
    InMemoryStorage storage{snap};

    std::mt19937 rng(7);
    std::normal_distribution<float> dist(0.0f, 1.0f);
    std::vector<float> query(DIM);
    for (auto& v : query) v = dist(rng);

    std::vector<std::pair<double, std::string>> expected;
    for (size_t i = 0; i < snap.count(); ++i) {
        expected.emplace_back(cosine(query, row_vector(snap, i)), snap.rows[i].id);
    }
    std::sort(expected.begin(), expected.end(), [](auto& a, auto& b) { return a.first > b.first; });

    const auto results = storage.search(query, 10);
    ASSERT_EQ(results.size(), 10u);
    for (size_t i = 0; i < results.size(); ++i) {
        EXPECT_EQ(results[i].id, expected[i].second) << "rank " << i;
        EXPECT_NEAR(results[i].score, expected[i].first, 1e-4);
    }
}

TEST(InMemoryStorageTest, ExactMatchScoresOne) {
    const Snapshot snap = random_snapshot(20);
    InMemoryStorage storage{snap};
    const auto results = storage.search(row_vector(snap, 13), 1);
    ASSERT_EQ(results.size(), 1u);
    EXPECT_EQ(results[0].id, snap.rows[13].id);
    EXPECT_NEAR(results[0].score, 1.0, 1e-5);
}

TEST(InMemoryStorageTest, TopKLargerThanCorpus) {
    InMemoryStorage storage{random_snapshot(4)};
    EXPECT_EQ(storage.search(std::vector<float>(DIM, 1.0f), 50).size(), 4u);
}

TEST(InMemoryStorageTest, MetadataFilter) {
    InMemoryStorage storage{random_snapshot(50)};
    const auto results = storage.search(std::vector<float>(DIM, 1.0f), 50, json{{"source", "odd"}});
    ASSERT_EQ(results.size(), 25u);
    for (const auto& r : results) EXPECT_EQ(r.metadata["source"], "odd");
}

TEST(InMemoryStorageTest, WrongDimensionIsInvalidArgument) {
    InMemoryStorage storage{random_snapshot(4)};
    EXPECT_THROW(storage.search(std::vector<float>(10, 1.0f), 1), InvalidArgument);
}

TEST(InMemoryStorageTest, WritesAreRejected) {
    InMemoryStorage storage{random_snapshot(2)};
    EXPECT_THROW(storage.insert(uid(1), "x", std::vector<float>(DIM, 0.1f), json::object()), InvalidArgument);
    EXPECT_THROW(storage.remove({uid(1)}), InvalidArgument);
}

TEST(JsonContainsTest, Semantics) {
    const json meta = {{"a", 1}, {"b", {{"c", "x"}, {"d", 2}}}, {"tags", {"p", "q"}}};
    EXPECT_TRUE(json_contains(meta, json::object()));
    EXPECT_TRUE(json_contains(meta, {{"a", 1}}));
    EXPECT_TRUE(json_contains(meta, {{"b", {{"c", "x"}}}}));
    EXPECT_TRUE(json_contains(meta, {{"tags", {"q"}}}));
    EXPECT_FALSE(json_contains(meta, {{"a", 2}}));
    EXPECT_FALSE(json_contains(meta, {{"missing", 1}}));
    EXPECT_FALSE(json_contains(meta, {{"tags", {"z"}}}));
}

TEST(HandleOpTest, SearchHealthAndErrors) {
    InMemoryStorage storage{random_snapshot(30)};

    const json health = handle_op(json{{"op", "health"}}, storage);
    EXPECT_EQ(health["status"], "ok");
    EXPECT_EQ(health["healthy"], true);
    EXPECT_EQ(health["total_chunks"], 30);

    const json search = handle_op(
        json{{"op", "search"}, {"embedding", std::vector<float>(DIM, 0.5f)}, {"top_k", 3}}, storage);
    EXPECT_EQ(search["status"], "ok");
    EXPECT_EQ(search["results"].size(), 3u);

    EXPECT_EQ(handle_op(json{{"op", "search"}, {"top_k", 3}}, storage)["code"], "INVALID_ARG");
    EXPECT_EQ(handle_op(json{{"op", "search"}, {"embedding", std::vector<float>(DIM, 0.5f)}, {"top_k", -1}},
                        storage)["code"], "INVALID_ARG");
    EXPECT_EQ(handle_op(json{{"op", "insert"}, {"id", "not-a-uuid"}}, storage)["code"], "INVALID_ARG");
    EXPECT_EQ(handle_op(json{{"op", "insert"}, {"id", uid(1)}, {"embedding", std::vector<float>(DIM, 0.5f)}},
                        storage)["code"], "INVALID_ARG");
    EXPECT_EQ(handle_op(json{{"op", "nope"}}, storage)["code"], "INVALID_ARG");

    EXPECT_EQ(json::parse(handle_request("not json", storage))["code"], "INVALID_ARG");
}
