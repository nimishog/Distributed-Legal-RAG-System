#include "ops.hpp"
#include <cctype>
#include <vector>

using json = nlohmann::json;

namespace {

json error_response(const std::string& code, const std::string& message) {
    return json{{"status", "error"}, {"code", code}, {"message", message}};
}

}  // namespace

bool is_valid_uuid(const std::string& id) {
    if (id.size() != 36) return false;
    for (size_t i = 0; i < id.size(); ++i) {
        char c = id[i];
        if (i == 8 || i == 13 || i == 18 || i == 23) {
            if (c != '-') return false;
        } else if (!std::isxdigit(static_cast<unsigned char>(c))) {
            return false;
        }
    }
    return true;
}

json handle_op(const json& req, StorageRepository& storage) {
    try {
        if (!req.is_object()) {
            return error_response("INVALID_ARG", "Request must be a JSON object");
        }
        const std::string op = req.value("op", "");

        if (op == "insert") {
            const std::string id = req.value("id", "");
            if (!is_valid_uuid(id)) {
                return error_response("INVALID_ARG", "id must be a valid UUID");
            }
            storage.insert(id,
                           req.value("text", ""),
                           req.value("embedding", std::vector<float>{}),
                           req.value("metadata", json::object()));
            return json{{"status", "ok"}};
        }

        if (op == "batch_insert") {
            const auto chunks = req.value("chunks", json::array());
            std::vector<InsertRequest> requests;
            requests.reserve(chunks.size());
            for (const auto& chunk : chunks) {
                InsertRequest ir;
                ir.id = chunk.value("id", "");
                if (!is_valid_uuid(ir.id)) {
                    return error_response("INVALID_ARG", "every chunk id must be a valid UUID");
                }
                ir.text = chunk.value("text", "");
                ir.embedding = chunk.value("embedding", std::vector<float>{});
                ir.metadata = chunk.value("metadata", json::object());
                requests.push_back(std::move(ir));
            }
            storage.batch_insert(requests);
            return json{{"status", "ok"}};
        }

        if (op == "search") {
            const auto embedding = req.value("embedding", std::vector<float>{});
            if (embedding.empty()) {
                return error_response("INVALID_ARG", "embedding is required");
            }
            const auto top_k_json = req.value("top_k", json(10));
            if (!top_k_json.is_number_integer() || top_k_json.get<long long>() <= 0) {
                return error_response("INVALID_ARG", "top_k must be a positive integer");
            }
            const size_t top_k = top_k_json.get<size_t>();
            const json filter = req.value("filter", json::object());

            const auto results = storage.search(embedding, top_k, filter);
            json items = json::array();
            for (const auto& r : results) {
                items.push_back(json{{"id", r.id}, {"text", r.text}, {"score", r.score}, {"metadata", r.metadata}});
            }
            return json{{"status", "ok"}, {"results", std::move(items)}};
        }

        if (op == "delete") {
            const auto ids = req.value("ids", std::vector<std::string>{});
            for (const auto& id : ids) {
                if (!is_valid_uuid(id)) {
                    return error_response("INVALID_ARG", "every id must be a valid UUID");
                }
            }
            storage.remove(ids);
            return json{{"status", "ok"}};
        }

        if (op == "health") {
            const auto health = storage.health();
            return json{{"status", health.healthy ? "ok" : "error"},
                        {"healthy", health.healthy},
                        {"message", health.message},
                        {"total_chunks", health.total_chunks},
                        {"latency_ms", health.latency.count()}};
        }

        return error_response("INVALID_ARG", "Unknown operation");

    } catch (const InvalidArgument& e) {
        return error_response("INVALID_ARG", e.what());
    } catch (const json::exception& e) {
        return error_response("INVALID_ARG", std::string("Malformed request: ") + e.what());
    } catch (const std::exception& e) {
        return error_response("INTERNAL", e.what());
    }
}

std::string handle_request(const std::string& raw, StorageRepository& storage) {
    json req;
    try {
        req = json::parse(raw);
    } catch (const json::exception&) {
        return error_response("INVALID_ARG", "Invalid JSON").dump();
    }
    return handle_op(req, storage).dump();
}
