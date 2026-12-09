#include "merge.hpp"
#include <algorithm>
#include <map>
#include <nlohmann/json.hpp>

using json = nlohmann::json;

std::string merge_search_results(const std::vector<std::string>& raw_responses,
                                 size_t top_k,
                                 size_t expected_shards,
                                 size_t replication) {
    size_t app_successes = 0;
    std::map<std::string, json> merged;

    for (const auto& raw : raw_responses) {
        if (raw.empty()) continue;
        try {
            const json resp = json::parse(raw);
            if (resp.value("status", "") != "ok") continue;
            app_successes++;
            for (const auto& item : resp.value("results", json::array())) {
                const std::string id = item.value("id", "");
                if (id.empty()) continue;
                const double score = item.value("score", 0.0);
                auto it = merged.find(id);
                if (it == merged.end() || score > it->second.value("score", 0.0)) {
                    merged[id] = item;
                }
            }
        } catch (const json::exception&) {
            continue;
        }
    }

    if (app_successes == 0) {
        return R"({"status":"error","code":"UPSTREAM_FAILED","message":"All upstreams failed"})";
    }

    std::vector<json> items;
    items.reserve(merged.size());
    for (auto& [id, item] : merged) {
        items.push_back(std::move(item));
    }
    // std::map iterates ids in order, and stable_sort keeps that order for
    // equal scores, so ties resolve deterministically.
    std::stable_sort(items.begin(), items.end(), [](const json& a, const json& b) {
        return a.value("score", 0.0) > b.value("score", 0.0);
    });
    if (items.size() > top_k) {
        items.resize(top_k);
    }

    json resp;
    resp["status"] = "ok";
    resp["results"] = items;
    const size_t failed = expected_shards > app_successes ? expected_shards - app_successes : 0;
    resp["partial"] = failed >= std::max<size_t>(replication, 1);
    resp["search_results_count"] = items.size();
    return resp.dump();
}
