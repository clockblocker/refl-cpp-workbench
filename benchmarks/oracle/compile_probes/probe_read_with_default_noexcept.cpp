// Compile probe: noexcept parity between TableStructParser::read_with_default
// and NamedTupleParser::read_view_with_default.
#include <rfl.hpp>
#include <rfl/json.hpp>
#include <rfl/parsing/TableStructParser.hpp>

struct Simple {
  int a = 1;
};

static_assert(
    noexcept(rfl::parsing::TableStructParser<
             rfl::json::Reader, rfl::json::Writer, Simple,
             rfl::Processors<rfl::DefaultIfMissing>>::
                 read_with_default(
                     std::declval<const rfl::json::Reader&>(),
                     std::declval<const rfl::json::Reader::InputVarType&>(),
                     std::declval<Simple*>())),
    "TableStructParser::read_with_default must be noexcept to match NamedTupleParser::read_view_with_default");

int main() { return 0; }
