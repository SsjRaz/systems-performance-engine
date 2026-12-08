cmake_minimum_required(VERSION 3.24)
project(SystemsPerformanceEngine VERSION 0.6.0 LANGUAGES CXX)

if(NOT UNIX)
    message(FATAL_ERROR "The initial engine supports POSIX platforms (macOS/Linux).")
endif()
if(NOT CMAKE_BUILD_TYPE AND NOT CMAKE_CONFIGURATION_TYPES)
    set(CMAKE_BUILD_TYPE Release CACHE STRING "Build type" FORCE)
endif()

option(SPE_ENABLE_SANITIZERS "Enable AddressSanitizer and UndefinedBehaviorSanitizer" OFF)
option(SPE_TEST_COMPOSE "Run the real Docker Compose, Spring Boot and PostgreSQL integration suite" OFF)
option(SPE_TEST_NATIVE_CPU "Run live Linux x86-64 gperftools study integration" OFF)
set(SPE_PYTHON_EXECUTABLE "" CACHE STRING "Override the default python3 interpreter for installed studies")
set(SPE_GIT_EXECUTABLE "git" CACHE STRING "Git executable for SPE's own study operations")
set(SPE_SOURCE_REVISION "" CACHE STRING "Full source commit for a package built from a verified source archive")
find_package(CURL 7.85 REQUIRED)

add_library(spe_options INTERFACE)
target_compile_features(spe_options INTERFACE cxx_std_20)
set(CMAKE_CXX_EXTENSIONS OFF)
if(CMAKE_CXX_COMPILER_ID MATCHES "Clang|GNU")
    target_compile_options(spe_options INTERFACE -Wall -Wextra -Wpedantic -Wconversion -Wshadow)
    if(SPE_ENABLE_SANITIZERS)
        target_compile_options(spe_options INTERFACE -fsanitize=address,undefined -fno-sanitize-recover=all -fno-omit-frame-pointer)
        target_link_options(spe_options INTERFACE -fsanitize=address,undefined)
    endif()
elseif(SPE_ENABLE_SANITIZERS)
    message(FATAL_ERROR "Sanitizers require Clang or GCC.")
endif()

find_package(Git QUIET)
set(SPE_REVISION "unknown")
if(NOT SPE_SOURCE_REVISION STREQUAL "")
    string(LENGTH "${SPE_SOURCE_REVISION}" SPE_REVISION_LENGTH)
    if(NOT SPE_REVISION_LENGTH EQUAL 40 OR NOT SPE_SOURCE_REVISION MATCHES "^[0-9a-f]+$")
        message(FATAL_ERROR "SPE_SOURCE_REVISION must be a full 40-character lowercase Git commit ID")
    endif()
    set(SPE_REVISION "${SPE_SOURCE_REVISION}")
elseif(Git_FOUND AND EXISTS "${PROJECT_SOURCE_DIR}/.git")
    execute_process(COMMAND "${GIT_EXECUTABLE}" rev-parse --short HEAD
        WORKING_DIRECTORY "${PROJECT_SOURCE_DIR}" OUTPUT_VARIABLE SPE_REVISION OUTPUT_STRIP_TRAILING_WHITESPACE)
    execute_process(COMMAND "${GIT_EXECUTABLE}" status --porcelain
        WORKING_DIRECTORY "${PROJECT_SOURCE_DIR}" OUTPUT_VARIABLE SPE_CHANGES OUTPUT_STRIP_TRAILING_WHITESPACE)
    if(SPE_CHANGES)
        string(APPEND SPE_REVISION "+dirty")
    endif()
endif()
string(TOUPPER "${CMAKE_BUILD_TYPE}" SPE_BUILD_TYPE_UPPER)
set(SPE_BUILD_FLAGS "${CMAKE_CXX_FLAGS} ${CMAKE_CXX_FLAGS_${SPE_BUILD_TYPE_UPPER}}")
if(CMAKE_CXX_COMPILER_ID MATCHES "Clang|GNU")
    string(APPEND SPE_BUILD_FLAGS " -std=c++20 -Wall -Wextra -Wpedantic -Wconversion -Wshadow")
    if(SPE_ENABLE_SANITIZERS)
        string(APPEND SPE_BUILD_FLAGS " -fsanitize=address,undefined -fno-sanitize-recover=all -fno-omit-frame-pointer")
    endif()
endif()
configure_file(src/build_info.hpp.in generated/spe/build_info.hpp @ONLY)

add_library(spe_core src/config.cpp src/config_json.cpp src/workload.cpp src/schedule.cpp src/engine.cpp src/verification.cpp src/result.cpp src/tls.cpp src/headers.cpp)
target_include_directories(spe_core PUBLIC include PRIVATE "${PROJECT_BINARY_DIR}/generated")
target_include_directories(spe_core SYSTEM PRIVATE third_party/nlohmann/include)
target_link_libraries(spe_core PUBLIC CURL::libcurl spe_options)
if(NOT APPLE)
    find_package(OpenSSL 1.1.1 REQUIRED COMPONENTS Crypto)
    target_link_libraries(spe_core PRIVATE OpenSSL::Crypto)
endif()
add_library(spe_comparison src/compare.cpp src/analyze.cpp src/profile.cpp)
target_include_directories(spe_comparison PUBLIC include)
target_include_directories(spe_comparison SYSTEM PRIVATE third_party/nlohmann/include)
target_link_libraries(spe_comparison PUBLIC spe_core)
add_executable(spe src/main.cpp)
target_link_libraries(spe PRIVATE spe_comparison)
# Keep the local study driver with its native engine when the executable moves.
set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS scripts/study.py scripts/study_compose.py scripts/onboarding.py scripts/study_command.py scripts/study_diagnosis.py scripts/study_cpu.py scripts/study_samples.py)
file(READ "${PROJECT_SOURCE_DIR}/scripts/study_samples.py" SPE_STUDY_SAMPLES)
file(READ "${PROJECT_SOURCE_DIR}/scripts/study_cpu.py" SPE_STUDY_CPU)
file(READ "${PROJECT_SOURCE_DIR}/scripts/study_diagnosis.py" SPE_STUDY_DIAGNOSIS)
file(READ "${PROJECT_SOURCE_DIR}/scripts/study_command.py" SPE_STUDY_COMMAND)
file(READ "${PROJECT_SOURCE_DIR}/scripts/onboarding.py" SPE_ONBOARDING)
file(READ "${PROJECT_SOURCE_DIR}/scripts/study.py" SPE_STUDY_SCRIPT)
file(READ "${PROJECT_SOURCE_DIR}/scripts/study_compose.py" SPE_STUDY_COMPOSE)
configure_file(src/study_script.hpp.in generated/spe/study_script.hpp @ONLY)
target_include_directories(spe PRIVATE "${PROJECT_BINARY_DIR}/generated")

include(CTest)
if(BUILD_TESTING)
    add_executable(spe_unit_tests tests/unit.cpp)
    target_link_libraries(spe_unit_tests PRIVATE spe_core)
    add_test(NAME unit COMMAND spe_unit_tests)
    find_package(Python3 3.10 REQUIRED COMPONENTS Interpreter)
    find_program(SPE_OPENSSL_PROGRAM openssl REQUIRED)
    if(SPE_TEST_COMPOSE)
        set(SPE_ONBOARDING_TEST_ARGS --compose)
    endif()
    add_test(NAME command_workload_study COMMAND "${Python3_EXECUTABLE}"
        "${PROJECT_SOURCE_DIR}/tests/command_study.py" --engine "$<TARGET_FILE:spe>")
    set_tests_properties(command_workload_study PROPERTIES TIMEOUT 180 LABELS "comparison;integration")
    add_test(NAME study_onboarding COMMAND "${Python3_EXECUTABLE}"
        "${PROJECT_SOURCE_DIR}/tests/onboarding.py" --engine "$<TARGET_FILE:spe>" ${SPE_ONBOARDING_TEST_ARGS})
    set_tests_properties(study_onboarding PROPERTIES TIMEOUT 90 LABELS "integration")
    add_test(NAME git_revision_study COMMAND "${Python3_EXECUTABLE}"
        "${PROJECT_SOURCE_DIR}/tests/study.py" --engine "$<TARGET_FILE:spe>")
    set_tests_properties(git_revision_study PROPERTIES TIMEOUT 180 LABELS "comparison;network;integration")
    add_test(NAME compose_model COMMAND "${Python3_EXECUTABLE}" "${PROJECT_SOURCE_DIR}/tests/compose_model.py")
    if(SPE_TEST_COMPOSE)
        add_test(NAME compose_postgres_study COMMAND "${Python3_EXECUTABLE}"
            "${PROJECT_SOURCE_DIR}/tests/compose_study.py" --engine "$<TARGET_FILE:spe>"
            --artifacts "${PROJECT_BINARY_DIR}/test-results/compose")
        set_tests_properties(compose_postgres_study PROPERTIES TIMEOUT 1500 RUN_SERIAL TRUE LABELS "compose;integration")
    endif()
    add_test(NAME integration COMMAND "${Python3_EXECUTABLE}"
        "${PROJECT_SOURCE_DIR}/tests/run_suite.py" --suite integration --engine "$<TARGET_FILE:spe>"
        --artifacts "${PROJECT_BINARY_DIR}/test-results/managed")
    add_test(NAME mixed_workload COMMAND "${Python3_EXECUTABLE}"
        "${PROJECT_SOURCE_DIR}/tests/run_suite.py" --suite mixed_workload --engine "$<TARGET_FILE:spe>"
        --artifacts "${PROJECT_BINARY_DIR}/test-results/managed")
    add_test(NAME comparison COMMAND "${Python3_EXECUTABLE}"
        "${PROJECT_SOURCE_DIR}/tests/run_suite.py" --suite comparison --engine "$<TARGET_FILE:spe>"
        --artifacts "${PROJECT_BINARY_DIR}/test-results/managed")
    add_test(NAME https COMMAND "${Python3_EXECUTABLE}"
        "${PROJECT_SOURCE_DIR}/tests/run_suite.py" --suite https --engine "$<TARGET_FILE:spe>"
        --openssl "${SPE_OPENSSL_PROGRAM}" --artifacts "${PROJECT_BINARY_DIR}/test-results/managed")
    add_test(NAME headers COMMAND "${Python3_EXECUTABLE}"
        "${PROJECT_SOURCE_DIR}/tests/run_suite.py" --suite headers --engine "$<TARGET_FILE:spe>"
        --openssl "${SPE_OPENSSL_PROGRAM}" --artifacts "${PROJECT_BINARY_DIR}/test-results/managed")
    add_test(NAME methods COMMAND "${Python3_EXECUTABLE}"
        "${PROJECT_SOURCE_DIR}/tests/run_suite.py" --suite methods --engine "$<TARGET_FILE:spe>"
        --openssl "${SPE_OPENSSL_PROGRAM}" --artifacts "${PROJECT_BINARY_DIR}/test-results/managed")
    add_test(NAME cpu_profile_comparison COMMAND "${Python3_EXECUTABLE}"
        "${PROJECT_SOURCE_DIR}/tests/profile_diff.py" --engine "$<TARGET_FILE:spe>")
    set_tests_properties(cpu_profile_comparison PROPERTIES TIMEOUT 120 LABELS "comparison;network;integration")
    if(SPE_TEST_NATIVE_CPU)
        add_test(NAME native_cpu_study COMMAND "${Python3_EXECUTABLE}"
            "${PROJECT_SOURCE_DIR}/tests/native_cpu_study.py" --engine "$<TARGET_FILE:spe>"
            --artifacts "${PROJECT_BINARY_DIR}/test-results/native-cpu")
        set_tests_properties(native_cpu_study PROPERTIES TIMEOUT 360 RUN_SERIAL TRUE LABELS "comparison;network;integration")
    endif()
    add_test(NAME paired_analysis COMMAND "${Python3_EXECUTABLE}"
        "${PROJECT_SOURCE_DIR}/tests/analysis.py" --engine "$<TARGET_FILE:spe>")
    set_tests_properties(paired_analysis PROPERTIES TIMEOUT 120 LABELS "comparison;network;integration")
    add_test(NAME response_verification COMMAND "${Python3_EXECUTABLE}"
        "${PROJECT_SOURCE_DIR}/tests/verification.py" --engine "$<TARGET_FILE:spe>" --openssl "${SPE_OPENSSL_PROGRAM}")
    set_tests_properties(response_verification PROPERTIES TIMEOUT 120 LABELS "tls;network;integration")
    add_test(NAME retention_unit COMMAND "${Python3_EXECUTABLE}"
        "${PROJECT_SOURCE_DIR}/tests/test_run_suite.py")
    add_test(NAME restoration_unit COMMAND "${Python3_EXECUTABLE}"
        "${PROJECT_SOURCE_DIR}/tests/test_restore_profiles.py")
    add_test(NAME experiment_unit COMMAND "${Python3_EXECUTABLE}"
        "${PROJECT_SOURCE_DIR}/tests/test_compare_petclinic.py")
    add_test(NAME target_unit COMMAND "${Python3_EXECUTABLE}"
        "${PROJECT_SOURCE_DIR}/tests/test_prepare_petclinic.py")
    set_tests_properties(integration mixed_workload PROPERTIES TIMEOUT 120 LABELS "network;integration")
    set_tests_properties(comparison PROPERTIES TIMEOUT 120 LABELS "comparison;network;integration")
    set_tests_properties(https PROPERTIES TIMEOUT 180 LABELS "tls;network;integration")
    set_tests_properties(headers PROPERTIES TIMEOUT 180 LABELS "headers;tls;network;integration")
    set_tests_properties(methods PROPERTIES TIMEOUT 180 LABELS "methods;tls;network;integration")
endif()
