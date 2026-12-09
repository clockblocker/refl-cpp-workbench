#include <gtest/gtest.h>

#include <chrono>
#include <cstddef>
#include <cstdint>
#include <filesystem>
#include <functional>
#include <map>
#include <memory>
#include <optional>
#include <ratio>
#include <rfl.hpp>
#include <rfl/json.hpp>
#include <string>
#include <string_view>
#include <type_traits>
#include <utility>
#include <vector>

namespace test_parser_trait_contracts {

// ---------------------------------------------------------------------------
// Duck-typing negative fixtures: types mimicking std::filesystem::path,
// std::reference_wrapper<T>, std::chrono::duration, and std::chrono::time_point
// ---------------------------------------------------------------------------

struct FakePathAggregate {
  std::string value;

  std::u8string u8string() const {
    return std::u8string(reinterpret_cast<const char8_t*>(value.data()),
                         value.size());
  }
  FakePathAggregate root_name() const { return FakePathAggregate{""}; }
  FakePathAggregate root_directory() const { return FakePathAggregate{"/"}; }
  FakePathAggregate parent_path() const { return FakePathAggregate{"/tmp"}; }
  FakePathAggregate extension() const { return FakePathAggregate{".txt"}; }
  FakePathAggregate lexically_normal() const { return *this; }

  bool operator==(const FakePathAggregate&) const = default;
};

struct FakePathRepr {
  std::string raw;
  int version;
  bool operator==(const FakePathRepr&) const = default;
};

class FakePathReflected {
 public:
  using ReflectionType = FakePathRepr;

  FakePathReflected() = default;
  explicit FakePathReflected(FakePathRepr _repr) : repr_(std::move(_repr)) {}

  const FakePathRepr& reflection() const { return repr_; }

  std::u8string u8string() const {
    return std::u8string(reinterpret_cast<const char8_t*>(repr_.raw.data()),
                         repr_.raw.size());
  }
  FakePathReflected root_name() const { return FakePathReflected{}; }
  FakePathReflected root_directory() const {
    return FakePathReflected{FakePathRepr{"/", repr_.version}};
  }
  FakePathReflected parent_path() const {
    return FakePathReflected{FakePathRepr{"/parent", repr_.version}};
  }
  FakePathReflected extension() const {
    return FakePathReflected{FakePathRepr{".ext", repr_.version}};
  }
  FakePathReflected lexically_normal() const { return *this; }

  bool operator==(const FakePathReflected&) const = default;

 private:
  FakePathRepr repr_{};
};

template <class T>
class FakeRefWrapper {
 public:
  using type = T;

  FakeRefWrapper(T& _ref) noexcept : ptr_(std::addressof(_ref)) {}
  FakeRefWrapper(T&&) = delete;
  FakeRefWrapper(const FakeRefWrapper&) noexcept = default;
  FakeRefWrapper& operator=(const FakeRefWrapper&) noexcept = default;

  T& get() const noexcept { return *ptr_; }
  operator T&() const noexcept { return *ptr_; }

 private:
  T* ptr_;
};

static_assert(std::is_trivially_copyable_v<FakeRefWrapper<int>>);
static_assert(sizeof(FakeRefWrapper<int>) == sizeof(void*));
static_assert(std::is_constructible_v<FakeRefWrapper<int>, int&>);
static_assert(!std::is_constructible_v<FakeRefWrapper<int>, int&&>);

struct FakeDuration {
  using rep = long;
  using period = std::ratio<1>;

  rep value = 0;

  constexpr rep count() const noexcept { return value; }
  static constexpr FakeDuration zero() noexcept { return FakeDuration{0}; }
  bool operator==(const FakeDuration&) const = default;
};

struct FakeTimePoint {
  using clock = std::chrono::system_clock;
  using duration = std::chrono::system_clock::duration;
  using rep = duration::rep;
  using period = duration::period;

  int64_t ticks = 0;

  duration time_since_epoch() const noexcept { return duration{ticks}; }
  bool operator==(const FakeTimePoint&) const = default;
};

struct FakeCustomClock {
  using rep = long long;
  using period = std::nano;
  using duration = std::chrono::nanoseconds;
  using time_point = std::chrono::time_point<FakeCustomClock>;
  static constexpr bool is_steady = false;
};

struct FakeTimePointCustomClock {
  using clock = FakeCustomClock;
  using duration = FakeCustomClock::duration;

  int64_t ticks = 0;

  duration time_since_epoch() const noexcept { return duration{ticks}; }
  bool operator==(const FakeTimePointCustomClock&) const = default;
};

// ---------------------------------------------------------------------------
// Compile-time trait contracts: negative duck-typing & positive std:: checks
// ---------------------------------------------------------------------------

// Negative checks: structural lookalikes MUST NOT match std-only parser traits.
static_assert(!rfl::parsing::is_filepath_v<FakePathAggregate>);
static_assert(!rfl::parsing::is_filepath_v<const FakePathAggregate&>);
static_assert(!rfl::parsing::is_filepath_v<FakePathReflected>);
static_assert(!rfl::parsing::is_filepath_v<std::string>);

static_assert(!rfl::parsing::is_reference_wrapper_v<FakeRefWrapper<int>>);
static_assert(
    !rfl::parsing::is_reference_wrapper_v<const FakeRefWrapper<int>&>);
static_assert(
    !rfl::parsing::is_reference_wrapper_v<FakeRefWrapper<const std::string>>);
static_assert(!rfl::parsing::is_reference_wrapper_v<int*>);

static_assert(!rfl::parsing::is_duration_v<FakeDuration>);
static_assert(!rfl::parsing::is_duration_v<const FakeDuration&>);
static_assert(!rfl::parsing::is_duration_v<int64_t>);

static_assert(!rfl::parsing::is_time_point_v<FakeTimePoint>);
static_assert(!rfl::parsing::is_time_point_v<const FakeTimePoint&>);
static_assert(!rfl::parsing::is_time_point_v<FakeTimePointCustomClock>);
static_assert(
    !rfl::parsing::is_time_point_v<std::chrono::steady_clock::time_point>);
static_assert(!rfl::parsing::is_time_point_v<FakeCustomClock::time_point>);

// Positive checks: exact std:: types (and cvref-qualified forms) MUST match.
static_assert(rfl::parsing::is_filepath_v<std::filesystem::path>);
static_assert(rfl::parsing::is_filepath_v<const std::filesystem::path&>);

static_assert(rfl::parsing::is_reference_wrapper_v<std::reference_wrapper<int>>);
static_assert(rfl::parsing::is_reference_wrapper_v<
              const std::reference_wrapper<const std::string>&>);

static_assert(rfl::parsing::is_duration_v<std::chrono::milliseconds>);
static_assert(rfl::parsing::is_duration_v<const std::chrono::seconds&>);
static_assert(
    rfl::parsing::is_duration_v<std::chrono::duration<double, std::ratio<1, 60>>>);

static_assert(
    rfl::parsing::is_time_point_v<std::chrono::system_clock::time_point>);
static_assert(
    rfl::parsing::is_time_point_v<const std::chrono::sys_seconds&>);
static_assert(
    rfl::parsing::is_time_point_v<
        std::chrono::time_point<std::chrono::system_clock,
                                std::chrono::milliseconds>>);

// ---------------------------------------------------------------------------
// Custom minimal mock Reader & Writer + incomplete BadReader & BadWriter
// ---------------------------------------------------------------------------

struct MockSample {
  int id;
  std::string name;
  bool operator==(const MockSample&) const = default;
};

struct RejectedType {
  int x;
};

struct MockReader {
  struct InputVarType {
    int int_val = 0;
    std::string str_val = {};
    bool is_null = false;
    std::map<std::string, InputVarType> obj_val = {};
    std::vector<InputVarType> arr_val = {};
  };
  using InputArrayType = std::vector<InputVarType>;
  using InputObjectType = std::map<std::string, InputVarType>;

  template <class T>
  static constexpr bool has_custom_constructor = false;

  rfl::Result<InputVarType> get_field_from_array(
      const size_t _idx, const InputArrayType& _arr) const noexcept {
    if (_idx >= _arr.size()) {
      return rfl::error("index out of bounds");
    }
    return _arr[_idx];
  }

  rfl::Result<InputVarType> get_field_from_object(
      const std::string& _name, const InputObjectType& _obj) const noexcept {
    const auto it = _obj.find(_name);
    if (it == _obj.end()) {
      return rfl::error("missing key");
    }
    return it->second;
  }

  bool is_empty(const InputVarType& _var) const noexcept {
    return _var.is_null;
  }

  template <class ArrayReader>
  std::optional<rfl::Error> read_array(const ArrayReader& _array_reader,
                                       const InputArrayType& _arr) const noexcept {
    for (auto v : _arr) {
      if (auto err = _array_reader.read(v)) {
        return err;
      }
    }
    return std::nullopt;
  }

  template <class ObjectReader>
  std::optional<rfl::Error> read_object(
      const ObjectReader& _object_reader,
      const InputObjectType& _obj) const noexcept {
    for (const auto& [k, v] : _obj) {
      auto copy = v;
      _object_reader.read(std::string_view(k), copy);
    }
    return std::nullopt;
  }

  template <class T>
  rfl::Result<T> to_basic_type(const InputVarType& _var) const noexcept {
    if constexpr (std::is_same_v<std::remove_cvref_t<T>, std::string>) {
      return _var.str_val;
    } else if constexpr (std::is_integral_v<std::remove_cvref_t<T>>) {
      return static_cast<T>(_var.int_val);
    } else {
      return rfl::error("unsupported basic type");
    }
  }

  rfl::Result<InputArrayType> to_array(const InputVarType& _var) const noexcept {
    return _var.arr_val;
  }

  rfl::Result<InputObjectType> to_object(
      const InputVarType& _var) const noexcept {
    return _var.obj_val;
  }

  template <class T>
  rfl::Result<T> use_custom_constructor(const InputVarType&) const noexcept {
    return rfl::error("no custom constructor");
  }
};

struct MockWriter {
  struct Node {
    std::string kind;
    std::string value;
    std::map<std::string, Node> fields;
    std::vector<Node> elements;
  };

  struct OutputArrayType {
    Node* node = nullptr;
  };
  struct OutputObjectType {
    Node* node = nullptr;
  };
  struct OutputVarType {
    Node* node = nullptr;
  };

  mutable Node root{};

  OutputArrayType array_as_root(const size_t) const noexcept {
    root = Node{.kind = "array", .value = {}, .fields = {}, .elements = {}};
    return OutputArrayType{&root};
  }

  OutputObjectType object_as_root(const size_t) const noexcept {
    root = Node{.kind = "object", .value = {}, .fields = {}, .elements = {}};
    return OutputObjectType{&root};
  }

  OutputVarType null_as_root() const noexcept {
    root = Node{.kind = "null", .value = {}, .fields = {}, .elements = {}};
    return OutputVarType{&root};
  }

  template <class T>
  OutputVarType value_as_root(const T& _val) const noexcept {
    root = Node{.kind = "value", .value = to_str(_val), .fields = {}, .elements = {}};
    return OutputVarType{&root};
  }

  OutputArrayType add_array_to_array(const size_t,
                                     OutputArrayType* _parent) const {
    _parent->node->elements.push_back(Node{.kind = "array", .value = {}, .fields = {}, .elements = {}});
    return OutputArrayType{&_parent->node->elements.back()};
  }

  OutputObjectType add_object_to_array(const size_t,
                                       OutputArrayType* _parent) const {
    _parent->node->elements.push_back(Node{.kind = "object", .value = {}, .fields = {}, .elements = {}});
    return OutputObjectType{&_parent->node->elements.back()};
  }

  OutputArrayType add_array_to_object(const std::string_view& _name,
                                      const size_t,
                                      OutputObjectType* _parent) const {
    auto& child = _parent->node->fields[std::string(_name)];
    child = Node{.kind = "array", .value = {}, .fields = {}, .elements = {}};
    return OutputArrayType{&child};
  }

  OutputObjectType add_object_to_object(const std::string_view& _name,
                                        const size_t,
                                        OutputObjectType* _parent) const {
    auto& child = _parent->node->fields[std::string(_name)];
    child = Node{.kind = "object", .value = {}, .fields = {}, .elements = {}};
    return OutputObjectType{&child};
  }

  template <class T>
  OutputVarType add_value_to_array(const T& _val,
                                   OutputArrayType* _parent) const {
    _parent->node->elements.push_back(
        Node{.kind = "value", .value = to_str(_val), .fields = {}, .elements = {}});
    return OutputVarType{&_parent->node->elements.back()};
  }

  template <class T>
  OutputVarType add_value_to_object(const std::string_view& _name,
                                    const T& _val,
                                    OutputObjectType* _parent) const {
    auto& child = _parent->node->fields[std::string(_name)];
    child = Node{.kind = "value", .value = to_str(_val), .fields = {}, .elements = {}};
    return OutputVarType{&child};
  }

  OutputVarType add_null_to_array(OutputArrayType* _parent) const {
    _parent->node->elements.push_back(Node{.kind = "null", .value = {}, .fields = {}, .elements = {}});
    return OutputVarType{&_parent->node->elements.back()};
  }

  OutputVarType add_null_to_object(const std::string_view& _name,
                                   OutputObjectType* _parent) const {
    auto& child = _parent->node->fields[std::string(_name)];
    child = Node{.kind = "null", .value = {}, .fields = {}, .elements = {}};
    return OutputVarType{&child};
  }

  void end_array(OutputArrayType*) const noexcept {}
  void end_object(OutputObjectType*) const noexcept {}

 private:
  template <class T>
  static std::string to_str(const T& _val) {
    if constexpr (std::is_same_v<std::remove_cvref_t<T>, std::string>) {
      return _val;
    } else if constexpr (std::is_same_v<std::remove_cvref_t<T>, bool>) {
      return _val ? "true" : "false";
    } else if constexpr (std::is_arithmetic_v<std::remove_cvref_t<T>>) {
      return std::to_string(_val);
    } else {
      return "<other>";
    }
  }
};

// Incomplete / malformed readers and writers to guard concept contracts.
struct BadReaderMissingTaggedUnions {
  using InputArrayType = int;
  using InputObjectType = int;
  using InputVarType = int;
  template <class T>
  static constexpr bool has_custom_constructor = false;
  bool is_empty(InputVarType) const { return false; }
  template <class AR>
  std::optional<rfl::Error> read_array(const AR&, InputArrayType) const {
    return std::nullopt;
  }
  template <class OR>
  std::optional<rfl::Error> read_object(const OR&, InputObjectType) const {
    return std::nullopt;
  }
  template <class T>
  rfl::Result<T> to_basic_type(InputVarType) const {
    return rfl::error("nope");
  }
  rfl::Result<InputArrayType> to_array(InputVarType) const { return 0; }
  rfl::Result<InputObjectType> to_object(InputVarType) const { return 0; }
  template <class T>
  rfl::Result<T> use_custom_constructor(InputVarType) const {
    return rfl::error("nope");
  }
};

struct BadReaderMissingToBasicType {
  using InputArrayType = int;
  using InputObjectType = int;
  using InputVarType = int;
  template <class T>
  static constexpr bool has_custom_constructor = false;
  rfl::Result<InputVarType> get_field_from_array(size_t, InputArrayType) const {
    return 0;
  }
  rfl::Result<InputVarType> get_field_from_object(const std::string&,
                                                  InputObjectType) const {
    return 0;
  }
  bool is_empty(InputVarType) const { return false; }
  template <class AR>
  std::optional<rfl::Error> read_array(const AR&, InputArrayType) const {
    return std::nullopt;
  }
  template <class OR>
  std::optional<rfl::Error> read_object(const OR&, InputObjectType) const {
    return std::nullopt;
  }
  rfl::Result<InputArrayType> to_array(InputVarType) const { return 0; }
  rfl::Result<InputObjectType> to_object(InputVarType) const { return 0; }
  template <class T>
  rfl::Result<T> use_custom_constructor(InputVarType) const {
    return rfl::error("nope");
  }
};

struct BadReaderWrongReturnType : MockReader {
  int is_empty(const InputVarType&) const noexcept { return 0; }
};

struct TypeRestrictedReader : MockReader {
  template <class T>
    requires(!std::is_same_v<std::remove_cvref_t<T>, RejectedType>)
  rfl::Result<T> to_basic_type(const InputVarType& _var) const noexcept {
    return MockReader::to_basic_type<T>(_var);
  }
};

struct BadWriterMissingEndObject {
  using OutputArrayType = int;
  using OutputObjectType = int;
  using OutputVarType = int;
  OutputArrayType array_as_root(size_t) const { return 0; }
  OutputObjectType object_as_root(size_t) const { return 0; }
  OutputVarType null_as_root() const { return 0; }
  template <class T>
  OutputVarType value_as_root(const T&) const {
    return 0;
  }
  OutputArrayType add_array_to_array(size_t, OutputArrayType*) const {
    return 0;
  }
  OutputObjectType add_object_to_array(size_t, OutputArrayType*) const {
    return 0;
  }
  OutputArrayType add_array_to_object(std::string_view, size_t,
                                      OutputObjectType*) const {
    return 0;
  }
  OutputObjectType add_object_to_object(std::string_view, size_t,
                                        OutputObjectType*) const {
    return 0;
  }
  template <class T>
  OutputVarType add_value_to_array(const T&, OutputArrayType*) const {
    return 0;
  }
  template <class T>
  OutputVarType add_value_to_object(std::string_view, const T&,
                                    OutputObjectType*) const {
    return 0;
  }
  OutputVarType add_null_to_array(OutputArrayType*) const { return 0; }
  OutputVarType add_null_to_object(std::string_view, OutputObjectType*) const {
    return 0;
  }
  void end_array(OutputArrayType*) const {}
};

struct BadWriterWrongReturnType : MockWriter {
  bool end_array(OutputArrayType*) const noexcept { return true; }
};

// Concept contract assertions.
static_assert(rfl::parsing::IsReader<rfl::json::Reader, int>);
static_assert(rfl::parsing::IsReader<rfl::json::Reader, MockSample>);
static_assert(rfl::parsing::IsWriter<rfl::json::Writer, int>);
static_assert(rfl::parsing::IsWriter<rfl::json::Writer, MockSample>);
static_assert(
    rfl::parsing::AreReaderAndWriter<rfl::json::Reader, rfl::json::Writer,
                                     MockSample>);

static_assert(rfl::parsing::SupportsTaggedUnions<MockReader>);
static_assert(rfl::parsing::IsReader<MockReader, int>);
static_assert(rfl::parsing::IsReader<MockReader, std::string>);
static_assert(rfl::parsing::IsReader<MockReader, MockSample>);
static_assert(rfl::parsing::IsWriter<MockWriter, int>);
static_assert(rfl::parsing::IsWriter<MockWriter, MockSample>);
static_assert(
    rfl::parsing::AreReaderAndWriter<MockReader, MockWriter, MockSample>);

static_assert(!rfl::parsing::IsReader<BadReaderMissingTaggedUnions, int>);
static_assert(!rfl::parsing::IsReader<BadReaderMissingToBasicType, int>);
static_assert(!rfl::parsing::IsReader<BadReaderWrongReturnType, int>);
static_assert(rfl::parsing::IsReader<TypeRestrictedReader, int>);
static_assert(!rfl::parsing::IsReader<TypeRestrictedReader, RejectedType>);

static_assert(!rfl::parsing::IsWriter<BadWriterMissingEndObject, int>);
static_assert(!rfl::parsing::IsWriter<BadWriterWrongReturnType, int>);
static_assert(
    !rfl::parsing::AreReaderAndWriter<BadReaderMissingToBasicType, MockWriter,
                                      int>);
static_assert(
    !rfl::parsing::AreReaderAndWriter<MockReader, BadWriterMissingEndObject,
                                      int>);
static_assert(!rfl::parsing::AreReaderAndWriter<TypeRestrictedReader,
                                                MockWriter, RejectedType>);

// ---------------------------------------------------------------------------
// Runtime tests verifying duck-typed types are NOT hijacked & parser arities
// ---------------------------------------------------------------------------

TEST(json, test_duck_typed_types_roundtrip_as_normal_types) {
  // FakePathAggregate must serialize as an object, not a bare string.
  const FakePathAggregate fp_agg{.value = "/tmp/example.txt"};
  const auto fp_agg_json = rfl::json::write(fp_agg);
  EXPECT_EQ(fp_agg_json, R"({"value":"/tmp/example.txt"})");
  const auto fp_agg_back = rfl::json::read<FakePathAggregate>(fp_agg_json);
  ASSERT_TRUE(fp_agg_back.has_value());
  EXPECT_EQ(*fp_agg_back, fp_agg);

  // FakePathReflected must use its ReflectionType (FakePathRepr), not ParserFilepath.
  const FakePathReflected fp_refl(FakePathRepr{.raw = "/var/log/a.log", .version = 3});
  const auto fp_refl_json = rfl::json::write(fp_refl);
  EXPECT_EQ(fp_refl_json, R"({"raw":"/var/log/a.log","version":3})");
  const auto fp_refl_back = rfl::json::read<FakePathReflected>(fp_refl_json);
  ASSERT_TRUE(fp_refl_back.has_value());
  EXPECT_EQ(*fp_refl_back, fp_refl);

  // FakeDuration must serialize as an object with field "value", even with DurationsAsCount.
  const FakeDuration fd{.value = 42};
  EXPECT_EQ(rfl::json::write(fd), R"({"value":42})");
  EXPECT_EQ(rfl::json::write<rfl::DurationsAsCount>(fd), R"({"value":42})");
  const auto fd_back = rfl::json::read<FakeDuration>(R"({"value":42})");
  ASSERT_TRUE(fd_back.has_value());
  EXPECT_EQ(*fd_back, fd);

  // FakeTimePoint must serialize as an object with field "ticks", not an ISO-8601 string.
  const FakeTimePoint ftp{.ticks = 987654};
  const auto ftp_json = rfl::json::write(ftp);
  EXPECT_EQ(ftp_json, R"({"ticks":987654})");
  const auto ftp_back = rfl::json::read<FakeTimePoint>(ftp_json);
  ASSERT_TRUE(ftp_back.has_value());
  EXPECT_EQ(*ftp_back, ftp);

  const FakeTimePointCustomClock ftp2{.ticks = 1234};
  EXPECT_EQ(rfl::json::write(ftp2), R"({"ticks":1234})");
}

TEST(json, test_std_parser_arity_contracts_and_roundtrip) {
  using P = rfl::Processors<>;
  using FP = rfl::parsing::ParserFilepath<rfl::json::Reader, rfl::json::Writer, P>;
  using RW = rfl::parsing::ParserReferenceWrapper<rfl::json::Reader,
                                                  rfl::json::Writer, int, P>;
  using DU = rfl::parsing::ParserDuration<rfl::json::Reader, rfl::json::Writer,
                                          int64_t, std::milli, P>;
  using TP = rfl::parsing::ParserTimePoint<
      rfl::json::Reader, rfl::json::Writer,
      std::chrono::system_clock::duration, P>;

  // Verify exact template specializations expose read/write/to_schema contracts.
  std::map<std::string, rfl::parsing::schema::Type> defs;
  EXPECT_TRUE(rfl::holds_alternative<rfl::parsing::schema::Type::String>(
      FP::to_schema(&defs).variant_));
  EXPECT_TRUE(rfl::holds_alternative<rfl::parsing::schema::Type::Int32>(
      RW::to_schema(&defs).variant_));
  EXPECT_TRUE(rfl::holds_alternative<rfl::parsing::schema::Type::Reference>(
      DU::to_schema(&defs).variant_));
  EXPECT_TRUE(rfl::holds_alternative<rfl::parsing::schema::Type::String>(
      TP::to_schema(&defs).variant_));

  // Exercise each real std:: type end-to-end through JSON read/write.
  const std::filesystem::path real_path("/tmp/sub/file.txt");
  const auto path_json = rfl::json::write(real_path);
  EXPECT_EQ(path_json, R"("/tmp/sub/file.txt")");
  const auto path_back = rfl::json::read<std::filesystem::path>(path_json);
  ASSERT_TRUE(path_back.has_value());
  EXPECT_EQ(*path_back, real_path);

  int target = 77;
  const auto ref_json = rfl::json::write(std::ref(target));
  EXPECT_EQ(ref_json, "77");

  const std::chrono::milliseconds dur(250);
  const auto dur_json = rfl::json::write(dur);
  EXPECT_EQ(dur_json, R"({"count":250,"unit":"milliseconds"})");
  const auto dur_back = rfl::json::read<std::chrono::milliseconds>(dur_json);
  ASSERT_TRUE(dur_back.has_value());
  EXPECT_EQ(*dur_back, dur);

  const auto dur_count_json = rfl::json::write<rfl::DurationsAsCount>(dur);
  EXPECT_EQ(dur_count_json, "250");
  const auto dur_count_back =
      rfl::json::read<std::chrono::milliseconds, rfl::DurationsAsCount>(
          dur_count_json);
  ASSERT_TRUE(dur_count_back.has_value());
  EXPECT_EQ(*dur_count_back, dur);

  const auto tp = std::chrono::sys_seconds{std::chrono::seconds{1700000000}};
  const auto tp_json = rfl::json::write(tp);
  EXPECT_EQ(tp_json, R"("2023-11-14T22:13:20Z")");
  const auto tp_back = rfl::json::read<std::chrono::sys_seconds>(tp_json);
  ASSERT_TRUE(tp_back.has_value());
  EXPECT_EQ(*tp_back, tp);
}

TEST(json, test_custom_mock_reader_and_writer_parser_execution) {
  using CustomParser =
      rfl::parsing::Parser<MockReader, MockWriter, MockSample, rfl::Processors<>>;
  using ParentRoot = typename rfl::parsing::Parent<MockWriter>::Root;

  MockWriter writer;
  const MockSample sample{.id = 9, .name = "custom"};
  CustomParser::write(writer, sample, ParentRoot{});
  EXPECT_EQ(writer.root.kind, "object");
  ASSERT_EQ(writer.root.fields.size(), 2u);
  EXPECT_EQ(writer.root.fields.at("id").value, "9");
  EXPECT_EQ(writer.root.fields.at("name").value, "custom");

  MockReader::InputVarType input;
  input.obj_val["id"] = MockReader::InputVarType{.int_val = 9};
  input.obj_val["name"] = MockReader::InputVarType{.str_val = "custom"};

  const MockReader reader;
  const auto parsed = CustomParser::read(reader, input);
  ASSERT_TRUE(parsed.has_value()) << parsed.error().what();
  EXPECT_EQ(*parsed, sample);

  std::map<std::string, rfl::parsing::schema::Type> defs;
  const auto sch = CustomParser::to_schema(&defs);
  EXPECT_TRUE(rfl::holds_alternative<rfl::parsing::schema::Type::Reference>(
      sch.variant_));
  EXPECT_FALSE(defs.empty());
}

}  // namespace test_parser_trait_contracts
