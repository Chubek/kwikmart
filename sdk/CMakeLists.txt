cmake_minimum_required(VERSION 3.21)
if(CMAKE_SOURCE_DIR STREQUAL CMAKE_CURRENT_SOURCE_DIR)
  project(KwikMartSDK VERSION 0.1.0 LANGUAGES C CXX)
  include(CTest)
endif()

set(kwik_sdk "${CMAKE_CURRENT_SOURCE_DIR}/sdk")
function(kwik_sdk_library name source standard)
  add_library(kwikmart_${name} STATIC "${kwik_sdk}/${name}/${source}")
  add_library(KwikMart::${name} ALIAS kwikmart_${name})
  target_include_directories(kwikmart_${name} PUBLIC "${kwik_sdk}/${name}")
  target_compile_features(kwikmart_${name} PUBLIC ${standard})
  set_target_properties(kwikmart_${name} PROPERTIES C_EXTENSIONS OFF CXX_EXTENSIONS OFF)
endfunction()

kwik_sdk_library(core kwikmart_plugin.c c_std_11)
kwik_sdk_library(pos kwik_pos.c c_std_11)
kwik_sdk_library(inventory inventory.cpp cxx_std_17)

option(KWIKMART_WASM_TESTS "Run the existing WAT/Node refill example" OFF)
if(BUILD_TESTING)
  find_package(Python3 3.10 REQUIRED COMPONENTS Interpreter)
  foreach(name IN ITEMS core pos inventory)
    if(name STREQUAL "inventory")
      set(src test.cpp)
    else()
      set(src test.c)
    endif()
    add_executable(kwikmart-${name}-test "${kwik_sdk}/${name}/${src}")
    target_link_libraries(kwikmart-${name}-test PRIVATE KwikMart::${name})
    set_target_properties(kwikmart-${name}-test PROPERTIES C_EXTENSIONS OFF CXX_EXTENSIONS OFF)
    # The existing SDK tests use assert(), including calls inside assert().
    if(MSVC)
      target_compile_options(kwikmart-${name}-test PRIVATE /UNDEBUG)
    else()
      target_compile_options(kwikmart-${name}-test PRIVATE -UNDEBUG)
    endif()
    add_test(NAME sdk.${name} COMMAND kwikmart-${name}-test)
  endforeach()

  function(kwik_python_suite name path testdir)
    add_test(NAME sdk.${name}
      COMMAND "${CMAKE_COMMAND}" -E env "PYTHONPATH=${kwik_sdk}/${path}"
        "${Python3_EXECUTABLE}" -B -m unittest discover -s "${kwik_sdk}/${testdir}")
  endfunction()
  kwik_python_suite(decision decision decision/tests)
  kwik_python_suite(extensions extensions extensions/tests)
  kwik_python_suite(maintenance maintenance maintenance)
  kwik_python_suite(security security security)
  kwik_python_suite(storage storage storage/tests)
  kwik_python_suite(supply . supply/tests)

  add_executable(kwikmart-receiving-to-checkout examples/receiving_to_checkout.cpp)
  target_link_libraries(kwikmart-receiving-to-checkout PRIVATE KwikMart::inventory KwikMart::pos)
  set_target_properties(kwikmart-receiving-to-checkout PROPERTIES CXX_EXTENSIONS OFF)
  set(demo_command "${CMAKE_COMMAND}" -E env "PYTHONPATH=${CMAKE_CURRENT_SOURCE_DIR}"
    "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/examples/verify_demo.py"
    "$<TARGET_FILE:kwikmart-receiving-to-checkout>")
  add_custom_target(kwikmart-demo COMMAND ${demo_command}
    DEPENDS kwikmart-receiving-to-checkout VERBATIM USES_TERMINAL)
  add_test(NAME sdk.receiving_to_checkout COMMAND ${demo_command})

  if(KWIKMART_WASM_TESTS)
    find_program(KWIKMART_WAT2WASM wat2wasm REQUIRED)
    find_program(KWIKMART_NODE NAMES node nodejs REQUIRED)
    set(refill_wasm "${CMAKE_CURRENT_BINARY_DIR}/refill.wasm")
    add_custom_command(OUTPUT "${refill_wasm}"
      COMMAND "${KWIKMART_WAT2WASM}" "${kwik_sdk}/wasm/refill.wat" -o "${refill_wasm}"
      DEPENDS "${kwik_sdk}/wasm/refill.wat" VERBATIM)
    add_custom_target(kwikmart-wasm-fixture ALL DEPENDS "${refill_wasm}")
    add_test(NAME sdk.wasm COMMAND "${KWIKMART_NODE}" "${kwik_sdk}/wasm/test.mjs" "${refill_wasm}")
  endif()
endif()
