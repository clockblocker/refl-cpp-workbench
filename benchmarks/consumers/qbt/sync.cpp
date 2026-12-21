// Reduced wire model for full snapshots and a sparse delta with a removal.
#include "../../json-guinea-pigs/suite_internal.hpp"
#include <rfl/json.hpp>
#include <map>
#include <optional>

namespace {
struct Torrent {
  std::string name;
  std::int64_t size;
  double progress;
  std::string category;
  std::vector<std::string> trackers;
};
struct Delta {
  std::optional<std::string> category;
  std::optional<double> progress;
};
template<class T>
struct Update {
  int rid;
  std::optional<bool> full_update;
  std::map<std::string, T> torrents;
  std::optional<std::vector<std::string>> torrents_removed;
};

Update<Torrent> full{1, true, {}, std::nullopt};
const Update<Delta> delta{2, std::nullopt, {{"0", {"new", 0.0}}},
                          std::vector<std::string>{"1"}};
}  // namespace

namespace json_guinea_pigs {
void init_sync(int scale) {
  for (int i = 0; i < scale; ++i)
    full.torrents.emplace(std::to_string(i), Torrent{
        "test \"file\"\n" + std::to_string(i), 5000000000LL + i,
        (i % 101) / 100.0, "test", {"http://127.0.0.1/announce"}});
  auto snapshot = rfl::json::write(full);
  auto change = rfl::json::write(delta);
  auto parsed = rfl::json::read<Update<Torrent>>(snapshot);
  auto patch = rfl::json::read<Update<Delta>>(change);
  if (!parsed || !patch || parsed->torrents.size() != static_cast<size_t>(scale) ||
      parsed->torrents.at("0").name != full.torrents.at("0").name ||
      parsed->torrents.at("0").size != 5000000000LL ||
      patch->rid != parsed->rid + 1 || patch->full_update ||
      patch->torrents.at("0").progress != 0.0 ||
      patch->torrents.at("0").category != "new" ||
      !patch->torrents_removed || patch->torrents_removed->at(0) != "1")
    throw std::runtime_error("snapshot or sparse delta failed verification");

  add_case("sync_snapshot", "qbt", "qbittorrent", "write",
           snapshot.size(), fnv1a_64_hex(snapshot), [](int n) -> uint64_t {
    uint64_t sum = 0;
    for (int i = 0; i < n; ++i) sum += rfl::json::write(full).size();
    return sum;
  });
  add_case("sync_delta", "qbt", "qbittorrent", "write",
           change.size(), fnv1a_64_hex(change), [](int n) -> uint64_t {
    uint64_t sum = 0;
    for (int i = 0; i < n; ++i) sum += rfl::json::write(delta).size();
    return sum;
  });
}
}  // namespace json_guinea_pigs
