# Upstream Queue External Test Suite (`queue-tests/`)

Standalone GoogleTest / CTest suite holding the **66 active test files** (+ 48 parked in `parked/`) for [`clockblocker/reflect-cpp`](https://github.com/clockblocker/reflect-cpp) `upstream-queue` PRs.

Keeping exhaustive regression, edge-case, and scale tests here keeps `upstream-queue` diffs focused on production library code (while `upstream-queue` retains only the minimal upstream-CI compatibility updates to existing tests). When an upstream maintainer requests focused tests for an individual PR, copy or link the relevant file from this directory.

## Build & Run

```bash
# Core suites (Generic, JSON, CLI, C-arrays/inheritance, header-only linkage)
cmake -S queue-tests -B build-queue-tests -G Ninja \
  -DREFLECTCPP_SOURCE_DIR=/path/to/reflect-cpp \
  -DCMAKE_BUILD_TYPE=Release
cmake --build build-queue-tests -j
ctest --test-dir build-queue-tests --output-on-failure

# Enable optional format suites as needed (YAML, XML, BSON, CBOR, FlexBuffers, UBJSON, Avro, Cap'n Proto)
cmake -S queue-tests -B build-queue-tests -G Ninja \
  -DREFLECTCPP_SOURCE_DIR=/path/to/reflect-cpp \
  -DQUEUE_TESTS_ALL_FORMATS=ON \
  -DCMAKE_PREFIX_PATH=/path/to/deps-prefix
```

## Test Inventory

| Test File | Lines | Covers PR / Change |
| :--- | ---: | :--- |
| [`avro/test_description_deprecated_named_type.cpp`](./avro/test_description_deprecated_named_type.cpp) | 73 | `#252` fix(schema): unwrap Type::Description and Type::Deprecated in Avro and Cap'n Proto helpers |
| [`bson/test_bson_reader_and_writer_safety.cpp`](./bson/test_bson_reader_and_writer_safety.cpp) | 192 | `#288` fix(bson): fix Reader stack-use-after-return UB and Writer array builder leak |
| [`bson/test_large_nested_objects.cpp`](./bson/test_large_nested_objects.cpp) | 95 | `#245` perf(bson): use O(D) deque stack in bson::Writer |
| [`capnproto/test_description_deprecated_named_type.cpp`](./capnproto/test_description_deprecated_named_type.cpp) | 80 | `#252` fix(schema): unwrap Type::Description and Type::Deprecated in Avro and Cap'n Proto helpers |
| [`capnproto/test_enum_name_sanitization.cpp`](./capnproto/test_enum_name_sanitization.cpp) | 82 | `#271` fix(capnproto): sanitize non-identifier Literal names in generated enum schemas |
| [`capnproto/test_error_safety.cpp`](./capnproto/test_error_safety.cpp) | 199 | `#224` fix(capnproto): return rfl::Error on Cap'n Proto reader exceptions |
| [`capnproto/test_large_union.cpp`](./capnproto/test_large_union.cpp) | 183 | `#328` perf(capnproto): O(1) union discriminant lookup via which() |
| [`capnproto/test_numeric_list_fast_path.cpp`](./capnproto/test_numeric_list_fast_path.cpp) | 289 | `#216` perf(capnproto): typed capnp::List<T> fast path for numeric vectors and arrays |
| [`capnproto/test_packed_write.cpp`](./capnproto/test_packed_write.cpp) | 154 | `#263` perf(capnproto): pack messages directly into std::vector<char> |
| [`capnproto/test_vectorstring.cpp`](./capnproto/test_vectorstring.cpp) | 190 | `#214` fix(capnproto): support rfl::Vectorstring in struct fields and unions |
| [`cbor/test_object_lookup.cpp`](./cbor/test_object_lookup.cpp) | 73 | `#330` perf(cbor): O(log M) object key lookup with is_object guard |
| [`cli/test_cli_reader_lower_bound.cpp`](./cli/test_cli_reader_lower_bound.cpp) | 198 | `#332` perf(cli): use lower_bound subtree skipping in cli::Reader |
| [`flexbuffers/test_object_lookup.cpp`](./flexbuffers/test_object_lookup.cpp) | 82 | `#329` perf(flexbuf): O(log M) binary-search object key lookup |
| [`flexbuffers/test_single_buffer_write.cpp`](./flexbuffers/test_single_buffer_write.cpp) | 58 | `#327` perf(flexbuf): eliminate intermediate uint8_t buffer copy in flexbuf::write |
| [`generic/test_enum_queue.cpp`](./generic/test_enum_queue.cpp) | 55 | `#226` fix(enums): backport enchantum MSVC 64-bit enum cast suffix fix |
| [`generic/test_field_extractor_dedup.cpp`](./generic/test_field_extractor_dedup.cpp) | 56 | `#333` refactor(reflection): deduplicate 2,800-line C++20 field_extractor table via constexpr apply_to_fields_impl |
| [`generic/test_generic_zero_copy.cpp`](./generic/test_generic_zero_copy.cpp) | 234 | `#232` perf(generic): eliminate O(N*D) subtree deep copies in Generic construction, write, and is_empty |
| [`generic/test_named_tuple_rvalue_moves.cpp`](./generic/test_named_tuple_rvalue_moves.cpp) | 67 | `#325` perf(named-tuple): move fields in NamedTuple rvalue operator*, and_then, transform, and replace |
| [`generic/test_object_cursor_and_transparent_lookup.cpp`](./generic/test_object_cursor_and_transparent_lookup.cpp) | 91 | `#310` fix(object): reset lookup cursor on move and add transparent string_view lookups |
| [`generic/test_ptr_tuple_header_guards.cpp`](./generic/test_ptr_tuple_header_guards.cpp) | 36 | `#323` fix(headers): fix swapped include guards in ptr_field_tuple_t.hpp and ptr_named_tuple_t.hpp |
| [`generic/test_string_to_enum.cpp`](./generic/test_string_to_enum.cpp) | 243 | `#76` feat(enums): accept std::string_view in rfl::string_to_enum (#565) |
| [`generic/test_strings.cpp`](./generic/test_strings.cpp) | 107 | `#222` perf(strings): fix O(N^2) replace_all and split and empty-needle infinite loops |
| [`generic/test_to_named_tuple_lvalue.cpp`](./generic/test_to_named_tuple_lvalue.cpp) | 58 | `#289` fix(core): preserve lvalue structs in rfl::to_named_tuple |
| [`generic/test_tuple_concat_and_result_move.cpp`](./generic/test_tuple_concat_and_result_move.cpp) | 39 | `#322` fix(core): fix tuple::concat const& and cpp20::Result move-assignment |
| [`generic/test_tuple_queue.cpp`](./generic/test_tuple_queue.cpp) | 315 | `#229` perf(tuple): replace O(N^2) calculate_positions fold and per-index Tuple lambdas |
| [`generic/test_validator_formatting.cpp`](./generic/test_validator_formatting.cpp) | 200 | `#135` perf(headers): trim <functional>, <sstream>, and unused <map> from thin headers |
| [`generic/test_vector_output_stream_buf.cpp`](./generic/test_vector_output_stream_buf.cpp) | 39 | `#311` perf(boost_serialization): stream directly into std::vector<char> in write() |
| [`generic/test_visit_tree_dedup.cpp`](./generic/test_visit_tree_dedup.cpp) | 35 | `#326` perf(internal): deduplicate VisitTree/VisitorWrapper and drop unused TaggedUnion include |
| [`header_only/test_headers_only.cpp`](./header_only/test_headers_only.cpp) | 230 | `#266` perf(headers): trim unused and replaceable heavy STL includes from core headers |
| [`json/test_all_of_queue.cpp`](./json/test_all_of_queue.cpp) | 72 | `#220` fix(parsing): prevent std::terminate() at noexcept validation, map-key, and default boundaries |
| [`json/test_atomic_is_atomic.cpp`](./json/test_atomic_is_atomic.cpp) | 157 | `#294` perf(atomic): lightweight apply_to_fields detection for atomic::is_atomic_v |
| [`json/test_concept_caching.cpp`](./json/test_concept_caching.cpp) | 33 | `#302` perf(headers): trim residual dead includes and cache IsReader/IsWriter base concepts |
| [`json/test_error_details_queue.cpp`](./json/test_error_details_queue.cpp) | 48 | `#231` fix(error): preserve structured Error::details() paths in FieldVariantReader and ParserTaggedUnion |
| [`json/test_extra_fields_key_collision.cpp`](./json/test_extra_fields_key_collision.cpp) | 81 | `#221` fix(parsing): capture input keys matching ExtraFields member name |
| [`json/test_has_default_val.cpp`](./json/test_has_default_val.cpp) | 290 | `#126` perf(internal): add apply_to_fields and avoid NamedTuple in HasDefaultVal |
| [`json/test_hex_oct_zero_alloc.cpp`](./json/test_hex_oct_zero_alloc.cpp) | 140 | `#303` perf(wrappers): replace <sstream> in Hex and Oct with zero-allocation bit-shift helpers |
| [`json/test_integer_bounds_schema.cpp`](./json/test_integer_bounds_schema.cpp) | 127 | `#241` feat(json-schema): add rfl::IntegerBounds opt-in processor (#683) |
| [`json/test_integers_queue.cpp`](./json/test_integers_queue.cpp) | 50 | `#132` fix(json): reject uint64 > INT64_MAX instead of silently wrapping into signed integers |
| [`json/test_invoke_result_decltype.cpp`](./json/test_invoke_result_decltype.cpp) | 191 | `#210` fix(headers): replace remaining std::invoke_result with decltype for MSVC 14.52 (#805) |
| [`json/test_json_schema_one_of.cpp`](./json/test_json_schema_one_of.cpp) | 221 | `#247` feat(json-schema): add rfl::VariantsAsOneOf opt-in processor (#375) |
| [`json/test_map_reader_hint.cpp`](./json/test_map_reader_hint.cpp) | 312 | `#215` perf(parsing): use emplace_hint(end()) for ordered maps in MapReader |
| [`json/test_marker_processors_and_add_struct_name.cpp`](./json/test_marker_processors_and_add_struct_name.cpp) | 49 | `#308` perf(processors): eliminate marker Processor NamedTuple copies and construct AddStructName directly |
| [`json/test_named_tuple_inline_policy.cpp`](./json/test_named_tuple_inline_policy.cpp) | 199 | `#291` perf(parsing): gate NamedTupleParser forced inlining to small structs (<= 4 fields) |
| [`json/test_nth_element_and_field_names.cpp`](./json/test_nth_element_and_field_names.cpp) | 270 | `#246` perf(internal): O(1) nth_element_t and guaranteed O(N log N) no_duplicate_field_names |
| [`json/test_num_fields.cpp`](./json/test_num_fields.cpp) | 106 | `#233` perf(internal): use O(log N) exponential + binary search in cpp20::num_fields |
| [`json/test_numeric_map_keys_and_fail_fast.cpp`](./json/test_numeric_map_keys_and_fail_fast.cpp) | 47 | `#305` perf(parsing): zero-allocation numeric map keys and FailFast support in MapReader/MapParser |
| [`json/test_one_of_queue.cpp`](./json/test_one_of_queue.cpp) | 41 | `#211` fix(validation): fix rfl::OneOf broken .and_then().or_else() composition |
| [`json/test_optional_variant_schema.cpp`](./json/test_optional_variant_schema.cpp) | 51 | `#227` fix(json-schema): flatten nested anyOf for optional variants and rfl::Generic |
| [`json/test_schema_emitter_contracts.cpp`](./json/test_schema_emitter_contracts.cpp) | 533 | `#268` perf(json): emit JSON Schema directly via yyjson and decouple to_schema.hpp |
| [`json/test_schema_scale.cpp`](./json/test_schema_scale.cpp) | 382 | `#257` perf(schema): add Object::reserve, move-constructing schema::Type, and O(N) schema object insertion |
| [`json/test_schema_type_out_of_line_ctors.cpp`](./json/test_schema_type_out_of_line_ctors.cpp) | 35 | `#307` perf(schema): outline all 25 schema::Type Variant constructors into libreflectcpp |
| [`json/test_signed_bitflag_enums.cpp`](./json/test_signed_bitflag_enums.cpp) | 161 | `#287` fix(enums): use unsigned bit arithmetic for signed bitflag enums |
| [`json/test_std_byte_not_enum.cpp`](./json/test_std_byte_not_enum.cpp) | 71 | `#272` fix(enums): exclude std::byte from enum traits and ParserEnum dispatch |
| [`json/test_string_literal.cpp`](./json/test_string_literal.cpp) | 148 | `#243` feat(reflection): expose public rfl::StringLiteral header and constexpr helpers |
| [`json/test_string_literal_char_pack_fold.cpp`](./json/test_string_literal_char_pack_fold.cpp) | 74 | `#270` fix(reflection): avoid char-pack fold in StringLiteral construction |
| [`json/test_struct_lifecycle_and_table_contracts.cpp`](./json/test_struct_lifecycle_and_table_contracts.cpp) | 773 | `#267` perf(parsing): outline cold error formatters and schema wrapper helpers |
| [`json/test_type_name.cpp`](./json/test_type_name.cpp) | 30 | `#236` feat(reflection): add public rfl::type_name<T>() and rfl::type_name_v<T> |
| [`json/test_vector_reader_reserve_and_hint.cpp`](./json/test_vector_reader_reserve_and_hint.cpp) | 69 | `#304` perf(parsing): enable reserve() for hash containers in VectorReader and emplace_hint in VectorReader/TypedMapReader |
| [`json_c_arrays_and_inheritance/test_c_array_has_default_val.cpp`](./json_c_arrays_and_inheritance/test_c_array_has_default_val.cpp) | 33 | active queue regression coverage |
| [`ubjson/test_object_lookup.cpp`](./ubjson/test_object_lookup.cpp) | 73 | `#331` perf(ubjson): O(log M) object key lookup with is_object guard |
| [`xml/test_array_and_indent_fix.cpp`](./xml/test_array_and_indent_fix.cpp) | 50 | `#71` fix(xml): fix get_field_from_array index increment and write() indent forwarding |
| [`xml/test_xml_reader_v2_and_writer.cpp`](./xml/test_xml_reader_v2_and_writer.cpp) | 234 | `#312` perf(xml): lazy run-index sibling grouping in xml::Reader and avoid string copies in xml::Writer |
| [`yaml/test_generic_deep.cpp`](./yaml/test_generic_deep.cpp) | 37 | `#232` perf(generic): eliminate O(N*D) subtree deep copies in Generic construction, write, and is_empty |
| [`yaml/test_integers.cpp`](./yaml/test_integers.cpp) | 222 | `#217` fix(yaml): reject negative-to-unsigned wraparound, narrow integer overflow, and uint64_t write wraparound |
| [`yaml/test_non_scalar_keys.cpp`](./yaml/test_non_scalar_keys.cpp) | 122 | `#219` fix(yaml): return error on non-scalar mapping keys instead of silently skipping |
| [`yaml/test_recursive_alias.cpp`](./yaml/test_recursive_alias.cpp) | 116 | `#72` fix(yaml): guard rfl::yaml::Reader against recursive aliases and out-of-bounds literal marks |
