cmake_minimum_required(VERSION 3.23)
project(cuda_quantum_canary LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

# Match NVIDIA/cuda-quantum's hidden-visibility + PIC build environment
set(CMAKE_POSITION_INDEPENDENT_CODE ON)
set(CMAKE_CXX_VISIBILITY_PRESET hidden)
set(CMAKE_VISIBILITY_INLINES_HIDDEN ON)

if(NOT DEFINED WORKBENCH_REFLECTCPP_DIR OR "${WORKBENCH_REFLECTCPP_DIR}" STREQUAL "")
    message(FATAL_ERROR "WORKBENCH_REFLECTCPP_DIR must point to a reflect-cpp checkout")
endif()

# Exact CUDA-Q reflect-cpp build flags: YAML-only, JSON=OFF, bundled deps, no vcpkg
set(REFLECTCPP_BUILD_SHARED OFF CACHE BOOL "" FORCE)
set(REFLECTCPP_BUILD_TESTS OFF CACHE BOOL "" FORCE)
set(REFLECTCPP_BUILD_BENCHMARKS OFF CACHE BOOL "" FORCE)
set(REFLECTCPP_CHECK_HEADERS OFF CACHE BOOL "" FORCE)
set(REFLECTCPP_INSTALL OFF CACHE BOOL "" FORCE)
set(REFLECTCPP_YAML ON CACHE BOOL "" FORCE)
set(REFLECTCPP_JSON OFF CACHE BOOL "" FORCE)
set(REFLECTCPP_USE_BUNDLED_DEPENDENCIES ON CACHE BOOL "" FORCE)
set(REFLECTCPP_USE_VCPKG OFF CACHE BOOL "" FORCE)

# Locate yaml-cpp (system or vcpkg via CMAKE_PREFIX_PATH), or fetch 0.8.0 cleanly
if(NOT TARGET yaml-cpp::yaml-cpp)
    find_package(yaml-cpp CONFIG QUIET)
endif()

if(NOT TARGET yaml-cpp::yaml-cpp)
    include(FetchContent)
    set(YAML_CPP_BUILD_TESTS OFF CACHE BOOL "" FORCE)
    set(YAML_CPP_BUILD_TOOLS OFF CACHE BOOL "" FORCE)
    set(YAML_CPP_BUILD_CONTRIB OFF CACHE BOOL "" FORCE)
    set(YAML_CPP_INSTALL OFF CACHE BOOL "" FORCE)
    set(YAML_BUILD_SHARED_LIBS OFF CACHE BOOL "" FORCE)
    # CMake 4.x compatibility for subprojects with older cmake_minimum_required
    if(NOT DEFINED CMAKE_POLICY_VERSION_MINIMUM)
        set(CMAKE_POLICY_VERSION_MINIMUM 3.5)
    endif()

    if(DEFINED CUDAQ_CANARY_YAML_CPP_SOURCE_DIR AND NOT "${CUDAQ_CANARY_YAML_CPP_SOURCE_DIR}" STREQUAL "")
        FetchContent_Declare(
            yaml-cpp
            SOURCE_DIR "${CUDAQ_CANARY_YAML_CPP_SOURCE_DIR}"
        )
    else()
        FetchContent_Declare(
            yaml-cpp
            GIT_REPOSITORY https://github.com/jbeder/yaml-cpp.git
            GIT_TAG 0.8.0
            GIT_SHALLOW TRUE
        )
    endif()
    FetchContent_MakeAvailable(yaml-cpp)
endif()

add_subdirectory(
    "${WORKBENCH_REFLECTCPP_DIR}"
    "${CMAKE_CURRENT_BINARY_DIR}/reflect-cpp"
    EXCLUDE_FROM_ALL
)

# Helper to enforce explicit hidden visibility on all targets (including reflectcpp)
function(cudaq_canary_apply_visibility target_name)
    set_target_properties(${target_name} PROPERTIES
        CXX_VISIBILITY_PRESET hidden
        VISIBILITY_INLINES_HIDDEN ON
    )
endfunction()

cudaq_canary_apply_visibility(reflectcpp)

# TU 1: Static library exercising YAML parsing/serialization & static reflection
add_library(cudaq_canary_catalog STATIC
    src/catalog_parser.cpp
)
target_include_directories(cudaq_canary_catalog PUBLIC "${CMAKE_CURRENT_SOURCE_DIR}/src")
target_link_libraries(cudaq_canary_catalog PUBLIC reflectcpp)
cudaq_canary_apply_visibility(cudaq_canary_catalog)

# Shared library boundary: links static PIC reflectcpp under -fvisibility=hidden
# and exports only a single C++ entry point to stress DSO hidden-visibility linkage
add_library(cudaq_canary_plugin SHARED
    src/plugin_boundary.cpp
)
target_include_directories(cudaq_canary_plugin PUBLIC "${CMAKE_CURRENT_SOURCE_DIR}/src")
target_link_libraries(cudaq_canary_plugin PRIVATE reflectcpp)
target_compile_definitions(cudaq_canary_plugin PRIVATE CUDAQ_CANARY_PLUGIN_BUILD=1)
cudaq_canary_apply_visibility(cudaq_canary_plugin)

# TU 2: Executable driver combining static multi-TU linkage + shared DSO boundary
add_executable(cudaq_canary_main
    src/main.cpp
)
target_include_directories(cudaq_canary_main PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}/src")
target_link_libraries(cudaq_canary_main PRIVATE
    cudaq_canary_catalog
    cudaq_canary_plugin
    reflectcpp
)
cudaq_canary_apply_visibility(cudaq_canary_main)

# Dedicated compile-only probe for rfl::internal::get_type_name_str_view<T>().
# Kept EXCLUDE_FROM_ALL because upstream v0.26.1 (433795b44) introduced a
# dangling-temporary bug in rfl::internal::get_type_name_str_view<T>() that
# breaks direct calls on main, #118, and all-linear-scale.
add_library(cudaq_canary_probe_type_name_str_view OBJECT EXCLUDE_FROM_ALL
    src/probe_get_type_name_str_view.cpp
)
target_include_directories(cudaq_canary_probe_type_name_str_view PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}/src")
target_link_libraries(cudaq_canary_probe_type_name_str_view PRIVATE reflectcpp)
cudaq_canary_apply_visibility(cudaq_canary_probe_type_name_str_view)

enable_testing()
add_test(NAME cuda_quantum_canary COMMAND cudaq_canary_main)
