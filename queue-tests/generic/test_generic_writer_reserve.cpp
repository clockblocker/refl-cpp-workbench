#include <gtest/gtest.h>

#include <cstddef>
#include <limits>
#include <rfl/generic/Writer.hpp>
#include <string>

namespace generic_writer_reserve {
using Writer = rfl::generic::Writer;

void check_array(const Writer& w, Writer::OutputArray out) {
  ASSERT_TRUE(out.val_->empty());
  ASSERT_GE(out.val_->capacity(), 12U);
  auto* initial = out.val_->data();
  for (int i = 0; i < 12; ++i) w.add_value_to_array(i, &out);
  EXPECT_EQ(out.val_->data(), initial);
  EXPECT_EQ(out.val_->size(), 12U);
}

void check_object(const Writer& w, Writer::OutputObject out) {
  ASSERT_TRUE(out.val_->empty());
  w.add_value_to_object("first", 1, &out);
  auto* initial = &*out.val_->begin();
  for (int i = 1; i < 12; ++i) {
    w.add_value_to_object(std::to_string(i), i, &out);
    ASSERT_EQ(&*out.val_->begin(), initial);
  }
  EXPECT_EQ(out.val_->size(), 12U);
}

TEST(GenericWriterReserve, HonoursRootAndNestedHints) {
  Writer w;
  check_array(w, w.array_as_root(12));
  check_object(w, w.object_as_root(12));
  auto array = w.array_as_root(2);
  check_array(w, w.add_array_to_array(12, &array));
  check_object(w, w.add_object_to_array(12, &array));
  auto object = w.object_as_root(2);
  check_array(w, w.add_array_to_object("dup", 12, &object));
  check_object(w, w.add_object_to_object("dup", 12, &object));
  EXPECT_EQ(object.val_->count("dup"), 2U);
}

TEST(GenericWriterReserve, HintsDoNotSetOrLimitSize) {
  Writer w;
  auto array = w.array_as_root(0);
  w.add_null_to_array(&array);
  EXPECT_EQ(array.val_->size(), 1U);
  auto obj = w.object_as_root(1);
  w.add_null_to_object("a", &obj);
  w.add_null_to_object("b", &obj);
  EXPECT_EQ(obj.val_->size(), 2U);
  auto unknown = w.array_as_root(std::numeric_limits<std::size_t>::max());
  EXPECT_TRUE(unknown.val_->empty());
}
}  // namespace generic_writer_reserve
