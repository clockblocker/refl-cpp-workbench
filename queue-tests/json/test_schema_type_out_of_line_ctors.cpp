#include <gtest/gtest.h>

#include <rfl/parsing/schema/Type.hpp>

namespace test_schema_type_out_of_line_ctors {

TEST(json, test_schema_type_out_of_line_ctors) {
  using T = rfl::parsing::schema::Type;
  T t_bool{T::Boolean{}};
  T t_bytes{T::Bytestring{}};
  T t_vstr{T::Vectorstring{}};
  T t_i32{T::Int32{}};
  T t_i64{T::Int64{}};
  T t_u32{T::UInt32{}};
  T t_u64{T::UInt64{}};
  T t_int{T::Integer{}};
  T t_flt{T::Float{}};
  T t_dbl{T::Double{}};
  T t_str{T::String{}};
  T t_ref{T::Reference{.name_ = "MyRef"}};
  EXPECT_TRUE(rfl::holds_alternative<T::Boolean>(t_bool.variant_));
  EXPECT_TRUE(rfl::holds_alternative<T::Bytestring>(t_bytes.variant_));
  EXPECT_TRUE(rfl::holds_alternative<T::Vectorstring>(t_vstr.variant_));
  EXPECT_TRUE(rfl::holds_alternative<T::Int32>(t_i32.variant_));
  EXPECT_TRUE(rfl::holds_alternative<T::Int64>(t_i64.variant_));
  EXPECT_TRUE(rfl::holds_alternative<T::UInt32>(t_u32.variant_));
  EXPECT_TRUE(rfl::holds_alternative<T::UInt64>(t_u64.variant_));
  EXPECT_TRUE(rfl::holds_alternative<T::Integer>(t_int.variant_));
  EXPECT_TRUE(rfl::holds_alternative<T::Float>(t_flt.variant_));
  EXPECT_TRUE(rfl::holds_alternative<T::Double>(t_dbl.variant_));
  EXPECT_TRUE(rfl::holds_alternative<T::String>(t_str.variant_));
  EXPECT_TRUE(rfl::holds_alternative<T::Reference>(t_ref.variant_));
}

}  // namespace test_schema_type_out_of_line_ctors
