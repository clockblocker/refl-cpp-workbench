#include <gtest/gtest.h>

#include <rfl/internal/ptr_field_tuple_t.hpp>
#if !defined(RFL_INTERNAL_PTR_FIELD_TUPLE_T_HPP_) || \
    defined(RFL_INTERNAL_PTR_NAMED_TUPLE_T_HPP_)
#error "ptr_field_tuple_t.hpp defined the wrong include guard"
#endif

#include <rfl/internal/ptr_named_tuple_t.hpp>
#ifndef RFL_INTERNAL_PTR_NAMED_TUPLE_T_HPP_
#error "ptr_named_tuple_t.hpp did not define RFL_INTERNAL_PTR_NAMED_TUPLE_T_HPP_"
#endif

#include <rfl/Field.hpp>
#include <string>
#include <type_traits>

namespace test_ptr_tuple_header_guards {

struct Record {
  std::string title;
  int count;
};

struct FieldRecord {
  rfl::Field<"title", std::string> title;
  rfl::Field<"count", int> count;
};

static_assert(!std::is_same_v<rfl::internal::ptr_named_tuple_t<Record>, void>);
static_assert(
    !std::is_same_v<rfl::internal::ptr_field_tuple_t<FieldRecord>, void>);

TEST(generic, test_ptr_tuple_header_guards_distinct) { SUCCEED(); }

}  // namespace test_ptr_tuple_header_guards
