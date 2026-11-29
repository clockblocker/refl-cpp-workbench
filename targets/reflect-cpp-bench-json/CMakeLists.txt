cmake_minimum_required(VERSION 3.23)
project(reflect_cpp_bench_json LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

if(NOT DEFINED WORKBENCH_REFLECTCPP_DIR)
    message(FATAL_ERROR "WORKBENCH_REFLECTCPP_DIR must point to a reflect-cpp checkout")
endif()

set(REFLECTCPP_BUILD_SHARED OFF CACHE BOOL "" FORCE)
set(REFLECTCPP_BUILD_TESTS OFF CACHE BOOL "" FORCE)
set(REFLECTCPP_BUILD_BENCHMARKS OFF CACHE BOOL "" FORCE)
set(REFLECTCPP_USE_VCPKG OFF CACHE BOOL "" FORCE)
set(REFLECTCPP_USE_BUNDLED_DEPENDENCIES ON CACHE BOOL "" FORCE)
set(REFLECTCPP_JSON ON CACHE BOOL "" FORCE)

add_subdirectory("${WORKBENCH_REFLECTCPP_DIR}" "${CMAKE_CURRENT_BINARY_DIR}/reflect-cpp" EXCLUDE_FROM_ALL)

find_package(benchmark CONFIG REQUIRED)
find_package(simdjson CONFIG REQUIRED)
find_package(nlohmann_json CONFIG REQUIRED)
find_package(RapidJSON CONFIG REQUIRED)

set(BENCH_SOURCES
    "${WORKBENCH_REFLECTCPP_DIR}/benchmarks/json/main.cpp"
    "${WORKBENCH_REFLECTCPP_DIR}/benchmarks/json/canada.cpp"
    "${WORKBENCH_REFLECTCPP_DIR}/benchmarks/json/licenses.cpp"
    "${WORKBENCH_REFLECTCPP_DIR}/benchmarks/json/person.cpp"
)

if(EXISTS "${WORKBENCH_REFLECTCPP_DIR}/benchmarks/all/parser_inlining_json.cpp")
    list(APPEND BENCH_SOURCES "${WORKBENCH_REFLECTCPP_DIR}/benchmarks/all/parser_inlining_json.cpp")
endif()

add_executable(reflect_cpp_bench_json ${BENCH_SOURCES})

# Expose bundled yyjson.h for upstream BM_*_yyjson benchmarks without duplicating yyjson symbols
set(_yyjson_inc_candidates
    "${WORKBENCH_REFLECTCPP_DIR}/src/reflectcpp/yyjson"
    "${WORKBENCH_REFLECTCPP_DIR}/include/rfl/thirdparty"
    "${WORKBENCH_REFLECTCPP_DIR}/thirdparty/yyjson"
)
foreach(_dir IN LISTS _yyjson_inc_candidates)
    if(EXISTS "${_dir}/yyjson.h")
        target_include_directories(reflect_cpp_bench_json SYSTEM PRIVATE "${_dir}")
    endif()
endforeach()

if(EXISTS "${WORKBENCH_REFLECTCPP_DIR}/benchmarks/all")
    target_include_directories(reflect_cpp_bench_json PRIVATE "${WORKBENCH_REFLECTCPP_DIR}/benchmarks/all")
endif()

if(DEFINED RAPIDJSON_INCLUDE_DIRS)
    target_include_directories(reflect_cpp_bench_json SYSTEM PRIVATE ${RAPIDJSON_INCLUDE_DIRS})
endif()

target_link_libraries(
    reflect_cpp_bench_json
    PRIVATE
    reflectcpp
    benchmark::benchmark
    simdjson::simdjson
    nlohmann_json::nlohmann_json
)
if(TARGET rapidjson)
    target_link_libraries(reflect_cpp_bench_json PRIVATE rapidjson)
endif()

# Stage benchmarks/data relative to the build directory so rfl::io::load_string("benchmarks/data/...") works
if(EXISTS "${WORKBENCH_REFLECTCPP_DIR}/benchmarks/data")
    file(MAKE_DIRECTORY "${CMAKE_CURRENT_BINARY_DIR}/benchmarks")
    file(COPY "${WORKBENCH_REFLECTCPP_DIR}/benchmarks/data" DESTINATION "${CMAKE_CURRENT_BINARY_DIR}/benchmarks")
endif()

enable_testing()
add_test(
    NAME reflect_cpp_bench_json_smoke
    COMMAND reflect_cpp_bench_json --benchmark_min_time=0.01s --benchmark_filter=BM_person_read_reflect_cpp
    WORKING_DIRECTORY "${CMAKE_CURRENT_BINARY_DIR}"
)
