# WebAssembly builds of the OpenVSP core (WebVSP's engine).
# Added from src/CMakeLists.txt only when building with Emscripten.

# The engine reads some geoms' draw objects directly (engine.cpp), so it needs what
# geom_core's headers include.
SET( VSP_WASM_INCLUDES
    ${CodeEli_INCLUDE_DIRS} ${GEOM_API_INCLUDE_DIR} ${GEOM_CORE_INCLUDE_DIR} ${LIBIGES_INCLUDE_DIR}
    ${UTIL_INCLUDE_DIR} ${UTIL_API_INCLUDE_DIR} ${XMLVSP_INCLUDE_DIR} ${VSP_SOURCE_DIR}
    ${ANGELSCRIPT_INCLUDE_DIR} ${CLIPPER2_INCLUDE_DIR} ${CMINPACK_INCLUDE_DIR} ${DELABELLA_INCLUDE_DIR}
    ${LIBIGL_INCLUDE_DIR} ${LIBXML2_INCLUDE_DIR} ${NANOFLANN_INCLUDE_DIR} ${PINOCCHIO_INCLUDE_DIR}
    ${ROBUST_INCLUDE_DIR} ${STB_INCLUDE_DIR} ${TRIANGLE_INCLUDE_DIR} ${TRITRI_INCLUDE_DIR}
    ${WAVEDRAGEL_INCLUDE_DIR} ${GTE_INCLUDE_DIR} )

# Node smoke test: build, tessellate and round-trip a model.
ADD_EXECUTABLE( vsp_wasm_smoke smoke.cpp )
TARGET_LINK_LIBRARIES( vsp_wasm_smoke Eigen3::Eigen ${VSP_LIBRARIES_API_FIRST} )
TARGET_INCLUDE_DIRECTORIES( vsp_wasm_smoke PRIVATE ${VSP_WASM_INCLUDES} )
TARGET_LINK_OPTIONS( vsp_wasm_smoke PRIVATE -sALLOW_MEMORY_GROWTH=1 -sSTACK_SIZE=8MB )

# VSPAERO's programs, run by the page in workers when OpenVSP "starts" them (WebProcess.h):
# each an ES module exporting a factory; every run gets a fresh instance (like a process).
#   const p = await createProgram({ noInitialRun: true, print, printErr }); p.FS...; p.callMain(args)
# Enable 128-bit WASM SIMD explicitly on solver and engine targets so incremental builds
# pick up vectorization even when toolchain init flags were cached earlier.
IF( TARGET vspaero_lib )
    TARGET_COMPILE_OPTIONS( vspaero_lib PRIVATE -O3 -msimd128 )
ENDIF()
FOREACH( prog vspaero vsploads )
    IF( TARGET ${prog} )
        TARGET_COMPILE_OPTIONS( ${prog} PRIVATE -O3 -msimd128 )
        SET_TARGET_PROPERTIES( ${prog} PROPERTIES SUFFIX .js )
        SET_PROPERTY( TARGET ${prog} APPEND PROPERTY LINK_OPTIONS
            -sMODULARIZE=1 -sEXPORT_ES6=1 -sEXPORT_NAME=createProgram
            -sENVIRONMENT=worker -sINVOKE_RUN=0 -sEXIT_RUNTIME=1 -sFORCE_FILESYSTEM=1
            -O3 -msimd128 -sASSERTIONS=0
            # VSPAERO has large static arrays (~70 MB).
            -sINITIAL_MEMORY=128MB -sALLOW_MEMORY_GROWTH=1 -sMAXIMUM_MEMORY=1536MB -sSTACK_SIZE=16MB
            -sPTHREAD_POOL_SIZE=1
            -sEXPORTED_RUNTIME_METHODS=FS,callMain )
    ENDIF()
ENDFOREACH()

# The engine module the web UI loads (vsp.js + vsp.wasm), an ES module exporting a factory:
#   const vsp = await createVspModule(); vsp.call(...); vsp.take(); vsp.FS.writeFile(...)
# OpenVSP runs main() on its own thread (PROXY_TO_PTHREAD); the page calls in from the
# browser's main thread (see engine.cpp). Needs a cross-origin isolated page (threads).
# Opt in only for an isolated reentry-test build; never enable in production.
OPTION( WEBVSP_PARM_REENTRY_TEST "Enable the test-only Parm reentry hook" OFF )
IF( WEBVSP_PARM_REENTRY_TEST )
    TARGET_COMPILE_DEFINITIONS( geom_core PRIVATE WEBVSP_PARM_REENTRY_TEST )
    ADD_EXECUTABLE( parm_reentry_test parm_reentry_test.cpp )
    TARGET_COMPILE_DEFINITIONS( parm_reentry_test PRIVATE WEBVSP_PARM_REENTRY_TEST )
    TARGET_INCLUDE_DIRECTORIES( parm_reentry_test PRIVATE ${VSP_WASM_INCLUDES} )
    TARGET_LINK_LIBRARIES( parm_reentry_test Eigen3::Eigen ${VSP_LIBRARIES_API_FIRST} )
    TARGET_LINK_OPTIONS( parm_reentry_test PRIVATE -sALLOW_MEMORY_GROWTH=1 -sSTACK_SIZE=8MB )
ENDIF()

OPTION( WEBVSP_LIVE_BINARY_TEST "Enable the isolated live binary integration fixture" OFF )
IF( WEBVSP_LIVE_BINARY_TEST AND WEBVSP_PRODUCTION_BUILD )
    MESSAGE( FATAL_ERROR "WEBVSP_LIVE_BINARY_TEST cannot be enabled in a production build" )
ENDIF()
SET( VSP_ENGINE_SOURCES engine.cpp engine_state.cpp
    json.cpp
    model_serialization.cpp
    mesh_vspm.cpp
    model_watcher.cpp
    write_guard.cpp
    live_results.cpp
    modeling_ops.cpp
    geometry_inspection.cpp
    test_hooks.cpp
    write_preflight.cpp
    model_queries.cpp
    analysis_ops.cpp
    live_api_bridge.cpp
    section_ops.cpp
    parameter_ops.cpp
    surface_ops.cpp
    utility_ops.cpp
    model_edits.cpp
    model_files.cpp )
ADD_EXECUTABLE( vsp_wasm ${VSP_ENGINE_SOURCES} )
# Same job queue/ABI, linked to the non-GUI API library. No FLTK entry or GL stubs.
ADD_EXECUTABLE( vsp_worker ${VSP_ENGINE_SOURCES} )
SET_TARGET_PROPERTIES( vsp_worker PROPERTIES OUTPUT_NAME vsp_worker SUFFIX .js )
TARGET_INCLUDE_DIRECTORIES( vsp_worker PRIVATE ${VSP_WASM_INCLUDES} )
TARGET_COMPILE_OPTIONS( vsp_worker PRIVATE -msimd128 )
TARGET_LINK_LIBRARIES( vsp_worker Eigen3::Eigen ${VSP_LIBRARIES_API_FIRST} )
IF( WEBVSP_PRODUCTION_BUILD )
    TARGET_COMPILE_DEFINITIONS( vsp_worker PRIVATE WEBVSP_PRODUCTION_BUILD )
ENDIF()
TARGET_LINK_OPTIONS( vsp_worker PRIVATE
    -lembind -msimd128 -sMODULARIZE=1 -sEXPORT_ES6=1 -sEXPORT_NAME=createVspModule
    -sENVIRONMENT=worker -sPROXY_TO_PTHREAD=1 -sPTHREAD_POOL_SIZE=1
    -sINITIAL_MEMORY=128MB -sALLOW_MEMORY_GROWTH=1 -sMAXIMUM_MEMORY=1GB -sSTACK_SIZE=8MB
    -sEXPORTED_RUNTIME_METHODS=FS,PThread --profiling-funcs )
IF( WEBVSP_LIVE_BINARY_TEST )
    TARGET_COMPILE_DEFINITIONS( vsp_wasm PRIVATE WEBVSP_LIVE_BINARY_TEST )
ENDIF()
IF( WEBVSP_PRODUCTION_BUILD )
    TARGET_COMPILE_DEFINITIONS( vsp_wasm PRIVATE WEBVSP_PRODUCTION_BUILD )
ENDIF()
IF( WEBVSP_PARM_REENTRY_TEST )
    TARGET_COMPILE_DEFINITIONS( vsp_wasm PRIVATE WEBVSP_PARM_REENTRY_TEST )
ENDIF()
SET_TARGET_PROPERTIES( vsp_wasm PROPERTIES OUTPUT_NAME vsp SUFFIX .js )
TARGET_INCLUDE_DIRECTORIES( vsp_wasm PRIVATE ${VSP_WASM_INCLUDES} )
TARGET_COMPILE_OPTIONS( vsp_wasm PRIVATE -msimd128 )
IF( NOT VSP_NO_GRAPHICS )
    # With OpenVSP's GUI (FLTK on its headless platform), mirrored to the page.
    TARGET_COMPILE_DEFINITIONS( vsp_wasm PRIVATE VSP_WASM_GUI=1 )
    TARGET_INCLUDE_DIRECTORIES( vsp_wasm PRIVATE "${CMAKE_SOURCE_DIR}/gui_and_draw" )
    # The GUI never draws with OpenGL here: do-nothing GL (see gen_gl_stub.py).
    TARGET_SOURCES( vsp_wasm PRIVATE gl_stub.c )
    TARGET_LINK_LIBRARIES( vsp_wasm Eigen3::Eigen ${VSP_G_LIBRARIES_API_FIRST} )
ELSE()
    TARGET_LINK_LIBRARIES( vsp_wasm Eigen3::Eigen ${VSP_LIBRARIES_API_FIRST} )
ENDIF()
TARGET_LINK_OPTIONS( vsp_wasm PRIVATE
    -lembind -msimd128
    -sMODULARIZE=1 -sEXPORT_ES6=1 -sEXPORT_NAME=createVspModule
    -sENVIRONMENT=web,worker
    -sPROXY_TO_PTHREAD=1 -sPTHREAD_POOL_SIZE=2
    -sINITIAL_MEMORY=256MB -sALLOW_MEMORY_GROWTH=1 -sMAXIMUM_MEMORY=1536MB -sSTACK_SIZE=8MB
    -sEXPORTED_RUNTIME_METHODS=FS,PThread
    # Function names in stack traces (small; makes engine crashes diagnosable).
    --profiling-funcs )
