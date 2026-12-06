#ifndef OPS_HPP
#define OPS_HPP

#include "storage.hpp"
#include <string>
#include <nlohmann/json.hpp>

// Transport-independent request handling for a database shard.
//
// The same protocol ({"op": "insert"|"batch_insert"|"search"|"delete"|"health"})
// is served by the TCP Server (local docker-compose stack) and by the shard
// Lambda handler (serverless deployment). Both call into these functions so
// the wire semantics stay identical.

// Validate the canonical 8-4-4-4-12 UUID form used by legal_chunks.id.
bool is_valid_uuid(const std::string& id);

// Handle one parsed request and return the response object.
// Never throws: errors are returned as {"status":"error","code":...}.
nlohmann::json handle_op(const nlohmann::json& req, StorageRepository& storage);

// Parse a raw JSON request, handle it, and serialise the response.
std::string handle_request(const std::string& raw, StorageRepository& storage);

#endif
