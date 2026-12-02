cmake_minimum_required(VERSION 3.23)
project(refl_cpp_workbench_capnproto_bench LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

if(NOT DEFINED WORKBENCH_REFLECTCPP_DIR OR "${WORKBENCH_REFLECTCPP_DIR}" STREQUAL "")
    message(FATAL_ERROR "WORKBENCH_REFLECTCPP_DIR must point to a reflect-cpp checkout")
endif()

set(REFLECTCPP_BUILD_SHARED OFF CACHE BOOL "" FORCE)
set(REFLECTCPP_BUILD_TESTS OFF CACHE BOOL "" FORCE)
set(REFLECTCPP_BUILD_BENCHMARKS OFF CACHE BOOL "" FORCE)
set(REFLECTCPP_CHECK_HEADERS OFF CACHE BOOL "" FORCE)
set(REFLECTCPP_INSTALL OFF CACHE BOOL "" FORCE)
set(REFLECTCPP_USE_VCPKG OFF CACHE BOOL "" FORCE)
set(REFLECTCPP_USE_BUNDLED_DEPENDENCIES ON CACHE BOOL "" FORCE)
set(REFLECTCPP_JSON ON CACHE BOOL "" FORCE)
set(REFLECTCPP_CAPNPROTO ON CACHE BOOL "" FORCE)

find_package(CapnProto CONFIG REQUIRED)
find_package(ZLIB REQUIRED)

# Help capnp_generate_cpp locate capnp / capnpc-c++ when installed via vcpkg.
if(NOT CAPNP_EXECUTABLE)
    find_program(CAPNP_EXECUTABLE
        NAMES capnp
        HINTS "${CapnProto_DIR}/../../tools/capnproto"
    )
endif()
if(NOT CAPNPC_CXX_EXECUTABLE)
    find_program(CAPNPC_CXX_EXECUTABLE
        NAMES capnpc-c++
        HINTS "${CapnProto_DIR}/../../tools/capnproto"
    )
endif()
if(NOT CAPNP_INCLUDE_DIRECTORY)
    get_target_property(_capnp_inc CapnProto::capnp INTERFACE_INCLUDE_DIRECTORIES)
    if(_capnp_inc)
        list(GET _capnp_inc 0 CAPNP_INCLUDE_DIRECTORY)
    endif()
endif()

add_subdirectory(
    "${WORKBENCH_REFLECTCPP_DIR}"
    "${CMAKE_CURRENT_BINARY_DIR}/reflect-cpp"
    EXCLUDE_FROM_ALL
)

set(CAPNPC_SRC_PREFIX "${CMAKE_CURRENT_SOURCE_DIR}/schemas")
set(CAPNPC_OUTPUT_DIR "${CMAKE_CURRENT_BINARY_DIR}/generated")
file(MAKE_DIRECTORY "${CAPNPC_OUTPUT_DIR}")

capnp_generate_cpp(CAPNP_WIRE_SRCS CAPNP_WIRE_HDRS
    "${CMAKE_CURRENT_SOURCE_DIR}/schemas/logistics_batch.capnp"
    "${CMAKE_CURRENT_SOURCE_DIR}/schemas/heldout_shapes.capnp"
)

add_library(wb_capnp_native STATIC
    src/native_codec.cpp
    src/heldout_native.cpp
    ${CAPNP_WIRE_SRCS}
)
target_include_directories(wb_capnp_native
    PUBLIC
        "${CMAKE_CURRENT_SOURCE_DIR}/src"
        "${CAPNPC_OUTPUT_DIR}"
)
target_link_libraries(wb_capnp_native PUBLIC CapnProto::capnp CapnProto::kj)

add_library(wb_capnp_rfl STATIC
    src/rfl_codec.cpp
    src/heldout_rfl.cpp
)
target_include_directories(wb_capnp_rfl
    PUBLIC
        "${CMAKE_CURRENT_SOURCE_DIR}/src"
)
target_link_libraries(wb_capnp_rfl PUBLIC reflectcpp)
if(EXISTS "${WORKBENCH_REFLECTCPP_DIR}/include/rfl/capnproto/write.hpp")
    file(READ "${WORKBENCH_REFLECTCPP_DIR}/include/rfl/capnproto/write.hpp" _rfl_capnp_write_hdr)
    if(_rfl_capnp_write_hdr MATCHES "write_unpacked")
        target_compile_definitions(wb_capnp_rfl PRIVATE WB_CAPNP_HAS_UNPACKED=1)
    endif()
endif()
if(EXISTS "${WORKBENCH_REFLECTCPP_DIR}/include/rfl/capnproto/View.hpp")
    target_compile_definitions(wb_capnp_rfl PRIVATE WB_CAPNP_HAS_VIEW=1)
endif()
if(EXISTS "${WORKBENCH_REFLECTCPP_DIR}/include/rfl/capnproto/Builder.hpp")
    target_compile_definitions(wb_capnp_rfl PRIVATE WB_CAPNP_HAS_BUILDER=1)
endif()

add_executable(wb_capnproto_bench
    src/main.cpp
)
target_include_directories(wb_capnproto_bench PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}/src")
target_link_libraries(wb_capnproto_bench
    PRIVATE
        wb_capnp_native
        wb_capnp_rfl
        ZLIB::ZLIB
)

enable_testing()
add_test(NAME wb_capnproto_bench_verify COMMAND wb_capnproto_bench --verify --scale small)
add_test(NAME wb_capnproto_bench_verify_heldout COMMAND wb_capnproto_bench --verify --suite heldout --scale small)
