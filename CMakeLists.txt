cmake_minimum_required(VERSION 3.21)
project(KwikMart VERSION 0.1.0 LANGUAGES C CXX)

include(CTest)
add_subdirectory(sdk)
add_subdirectory(app)

if(BUILD_TESTING)
  add_executable(kwikmart-kernels-test kernels/tests/check.c)
  target_include_directories(kwikmart-kernels-test PRIVATE kernels)
  target_compile_features(kwikmart-kernels-test PRIVATE c_std_11)
  set_target_properties(kwikmart-kernels-test PROPERTIES C_EXTENSIONS OFF)
  add_test(NAME kernels.c COMMAND kwikmart-kernels-test)
endif()
