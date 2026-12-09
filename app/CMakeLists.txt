add_executable(kwikmart-pilot-inventory pilot/inventory_bridge.cpp)
target_link_libraries(kwikmart-pilot-inventory PRIVATE KwikMart::inventory)
set_target_properties(kwikmart-pilot-inventory PROPERTIES CXX_EXTENSIONS OFF)

add_executable(kwikmart-pilot-pos pilot/pos_bridge.cpp)
target_link_libraries(kwikmart-pilot-pos PRIVATE KwikMart::pos)
target_compile_features(kwikmart-pilot-pos PRIVATE cxx_std_17)
set_target_properties(kwikmart-pilot-pos PROPERTIES CXX_EXTENSIONS OFF)

set(hardware_fixtures "${PROJECT_SOURCE_DIR}/sdk/sdk/hardware")
add_executable(kwikmart-pilot-hardware-fixture pilot/hardware_fixture_bridge.cpp
  "${hardware_fixtures}/printer/kwik_printer_fixture.c"
  "${hardware_fixtures}/kwik_dispenser_fixture.c")
target_link_libraries(kwikmart-pilot-hardware-fixture PRIVATE KwikMart::hardware)
target_compile_features(kwikmart-pilot-hardware-fixture PRIVATE cxx_std_17)
set_target_properties(kwikmart-pilot-hardware-fixture PROPERTIES C_EXTENSIONS OFF CXX_EXTENSIONS OFF)

if(BUILD_TESTING)
  find_package(Python3 3.10 REQUIRED COMPONENTS Interpreter)
  add_test(NAME app.pilot_receiving
    COMMAND "${CMAKE_COMMAND}" -E env
    "PYTHONPATH=${PROJECT_SOURCE_DIR}:${PROJECT_SOURCE_DIR}/sdk"
    "${Python3_EXECUTABLE}" -B "${PROJECT_SOURCE_DIR}/tests/pilot_receiving.py"
    "$<TARGET_FILE:kwikmart-pilot-inventory>"
    "$<TARGET_FILE:kwikmart-pilot-pos>")
  set_tests_properties(app.pilot_receiving PROPERTIES TIMEOUT 90)
  add_test(NAME app.hardware_spool
    COMMAND "${Python3_EXECUTABLE}" -B -m unittest
      app.pilot.test_hardware_spool app.pilot.test_hardware_execution
    WORKING_DIRECTORY "${PROJECT_SOURCE_DIR}")
  set_tests_properties(app.hardware_spool PROPERTIES TIMEOUT 30)
  add_test(NAME app.hardware_reconciliation
    COMMAND "${CMAKE_COMMAND}" -E env
    "PYTHONPATH=${PROJECT_SOURCE_DIR}:${PROJECT_SOURCE_DIR}/sdk"
    "${Python3_EXECUTABLE}" -B -m unittest app.pilot.test_hardware_reconciliation
    WORKING_DIRECTORY "${PROJECT_SOURCE_DIR}")
  set_tests_properties(app.hardware_reconciliation PROPERTIES TIMEOUT 30)
  add_test(NAME app.hardware_host
    COMMAND "${CMAKE_COMMAND}" -E env
    "PYTHONPATH=${PROJECT_SOURCE_DIR}:${PROJECT_SOURCE_DIR}/sdk"
    "KWIK_TEST_POS=$<TARGET_FILE:kwikmart-pilot-pos>"
    "KWIK_TEST_HARDWARE=$<TARGET_FILE:kwikmart-pilot-hardware-fixture>"
    "${Python3_EXECUTABLE}" -B -m unittest app.pilot.test_hardware_host
    WORKING_DIRECTORY "${PROJECT_SOURCE_DIR}")
  set_tests_properties(app.hardware_host PROPERTIES TIMEOUT 30)
endif()
