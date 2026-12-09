cmake_minimum_required(VERSION 3.21)
project(KwikMart VERSION 0.1.0 LANGUAGES C CXX)

include(CTest)
add_subdirectory(sdk)
add_subdirectory(app)

set(KWIKMART_TILLY "" CACHE FILEPATH "Trusted Tilly executable for integration tests")
set(KWIKMART_CEPHYR "" CACHE FILEPATH "Trusted Cephyr executable for integration tests")

if((KWIKMART_TILLY AND NOT KWIKMART_CEPHYR) OR
   (KWIKMART_CEPHYR AND NOT KWIKMART_TILLY))
  message(FATAL_ERROR "Set both KWIKMART_TILLY and KWIKMART_CEPHYR, or neither.")
endif()

if(BUILD_TESTING)
  add_executable(kwikmart-kernels-test kernels/tests/check.c)
  target_include_directories(kwikmart-kernels-test PRIVATE kernels)
  target_compile_features(kwikmart-kernels-test PRIVATE c_std_11)
  set_target_properties(kwikmart-kernels-test PROPERTIES C_EXTENSIONS OFF)
  add_test(NAME kernels.c COMMAND kwikmart-kernels-test)

  if(KWIKMART_TILLY)
    find_program(KWIKMART_SH sh REQUIRED)
    add_test(NAME kernels.tilly COMMAND "${CMAKE_COMMAND}" -E env
      "CC=${CMAKE_C_COMPILER}" "${KWIKMART_SH}"
      "${PROJECT_SOURCE_DIR}/kernels/tests/check.sh"
      "${KWIKMART_TILLY}" "${KWIKMART_CEPHYR}")
    add_test(NAME app.tilly COMMAND "${KWIKMART_SH}"
      "${PROJECT_SOURCE_DIR}/tests/tilly-app.sh"
      "${KWIKMART_TILLY}" "${KWIKMART_CEPHYR}" "${CMAKE_C_COMPILER}")
    set_tests_properties(kernels.tilly app.tilly PROPERTIES TIMEOUT 90)
  endif()
endif()
