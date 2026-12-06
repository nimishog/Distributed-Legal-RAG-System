#include "shard_assignment.hpp"
#include "hash_ring.hpp"
#include <stdexcept>

std::string shard_node_id(size_t index) {
    return "shard-" + std::to_string(index);
}

std::vector<std::vector<size_t>> assign_to_shards(const std::vector<std::string>& ids,
                                                  size_t num_shards,
                                                  int replication) {
    if (num_shards == 0) throw std::invalid_argument("num_shards must be > 0");
    if (replication <= 0) throw std::invalid_argument("replication must be > 0");

    HashRing ring;  // default 50 virtual nodes, same as the router
    for (size_t i = 0; i < num_shards; ++i) {
        // host/port are irrelevant for placement.
        ring.add_node(shard_node_id(i), "unused", 0);
    }

    std::vector<std::vector<size_t>> placement(num_shards);
    for (size_t row = 0; row < ids.size(); ++row) {
        for (const auto& node : ring.get_nodes(ids[row], replication)) {
            const size_t shard = std::stoul(node.id.substr(node.id.find('-') + 1));
            placement.at(shard).push_back(row);
        }
    }
    return placement;
}
