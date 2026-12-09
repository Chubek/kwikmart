add_executable(kwikmart-pilot-inventory pilot/inventory_bridge.cpp)
target_link_libraries(kwikmart-pilot-inventory PRIVATE KwikMart::inventory)
set_target_properties(kwikmart-pilot-inventory PROPERTIES CXX_EXTENSIONS OFF)

add_executable(kwikmart-pilot-pos pilot/pos_bridge.cpp)
target_link_libraries(kwikmart-pilot-pos PRIVATE KwikMart::pos)
target_compile_features(kwikmart-pilot-pos PRIVATE cxx_std_17)
set_target_properties(kwikmart-pilot-pos PROPERTIES CXX_EXTENSIONS OFF)

if(BUILD_TESTING)
  find_package(Python3 3.10 REQUIRED COMPONENTS Interpreter)
  add_test(NAME app.pilot_receiving
    COMMAND "${CMAKE_COMMAND}" -E env
    "PYTHONPATH=${PROJECT_SOURCE_DIR}:${PROJECT_SOURCE_DIR}/sdk"
    "${Python3_EXECUTABLE}" -B "${PROJECT_SOURCE_DIR}/tests/pilot_receiving.py"
    "$<TARGET_FILE:kwikmart-pilot-inventory>"
    "$<TARGET_FILE:kwikmart-pilot-pos>")
  set_tests_properties(app.pilot_receiving PROPERTIES TIMEOUT 90)
endif()
