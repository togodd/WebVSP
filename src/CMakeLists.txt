CMAKE_MINIMUM_REQUIRED(VERSION 3.24)

PROJECT (VSP)

# Use this to see the command that CMake is using to build code
#SET(CMAKE_VERBOSE_MAKEFILE   ON  CACHE BOOL "" FORCE)

# add the OpenVSP specific cmake files to module path
set(CMAKE_MODULE_PATH ${VSP_SOURCE_DIR}/cmake ${CMAKE_MODULE_PATH})

INCLUDE( VSP_Version )

MESSAGE( STATUS "CMake version: ${CMAKE_VERSION}" )

SET( CMAKE_CXX_STANDARD 17 )

# Check release compiler inputs before configuring dependencies or creating targets.
INCLUDE( ${CMAKE_CURRENT_LIST_DIR}/cmake/WebVspProductionGuard.cmake )
WEBVSP_CHECK_PRODUCTION_BUILD()

IF(CMAKE_SYSTEM_PROCESSOR MATCHES "x86_64" OR CMAKE_SYSTEM_PROCESSOR MATCHES "amd64")
  SET(CMAKE_CXX_FLAGS "${CMAKE_CXX_FLAGS} -fPIC")
  SET(CMAKE_C_FLAGS "${CMAKE_C_FLAGS} -fPIC")
ENDIF()

IF( VSP_LIBRARY_PATH )
	INCLUDE( ${VSP_LIBRARY_PATH}/VSP_Libraries_Config.cmake )
ENDIF( VSP_LIBRARY_PATH )

IF(WIN32)
    # _USE_MATH_DEFINES is what makes math.h declare M_PI and its neighbours on MSVC, and it
    # has to be set before the first include of math.h anywhere in a translation unit.  A
    # header cannot arrange that for itself: math.h has an include guard, so if anything
    # earlier in the unit pulled it in already, a later define arrives too late and the
    # #include is a no-op.  On the command line it is in force before the first token of
    # every unit, which is the only place the guarantee holds.  Same species as NOMINMAX
    # beside it.
    ADD_DEFINITIONS(/D _CRT_SECURE_NO_WARNINGS /D "NOMINMAX" /D _USE_MATH_DEFINES /MP )
ENDIF(WIN32)

IF(WIN32)
  SET( WINSOCK_LIBRARIES
    wsock32
    ws2_32
  )
ELSE()
  SET( WINSOCK_LIBRARIES )
ENDIF()

INCLUDE( Today )
TODAY( VSPDATE )

CONFIGURE_FILE(
      ${VSP_SOURCE_DIR}/cmake/main.h.in
      ${VSP_BINARY_DIR}/main.h
)
INCLUDE_DIRECTORIES( ${VSP_BINARY_DIR} )

INCLUDE( extLibraryFind )

# Let the sources see VSP_NO_GRAPHICS too, not only the CMake scripts.
IF( VSP_NO_GRAPHICS )
	ADD_COMPILE_DEFINITIONS( VSP_NO_GRAPHICS )
ENDIF()

ADD_SUBDIRECTORY( external )

IF( NOT VSP_NO_GRAPHICS )
	SET ( GUI_AND_DRAW_INCLUDE_DIR ${PROJECT_SOURCE_DIR}/gui_and_draw )
	ADD_SUBDIRECTORY( vsp_graphic )
ENDIF()

SET(GEOM_API_INCLUDE_DIR ${PROJECT_SOURCE_DIR}/geom_api)
SET(UTIL_API_INCLUDE_DIR ${PROJECT_SOURCE_DIR}/util_api)
ADD_SUBDIRECTORY( util_api )

MESSAGE( STATUS "UTIL_API_INCLUDE_DIR = ${UTIL_API_INCLUDE_DIR}")


ADD_SUBDIRECTORY( util )
ADD_SUBDIRECTORY( xmlvsp )
ADD_SUBDIRECTORY( geom_core )
IF( WEBVSP_PRODUCTION_BUILD )
    TARGET_COMPILE_DEFINITIONS( geom_core PRIVATE WEBVSP_PRODUCTION_BUILD )
ENDIF()
ADD_SUBDIRECTORY( cfd_mesh )

IF( NOT VSP_NO_GRAPHICS )
	ADD_SUBDIRECTORY( gui_and_draw )
ENDIF()

ADD_SUBDIRECTORY( geom_api )

IF("${CMAKE_SYSTEM}" MATCHES "Linux")
    SET( LINUX_LIBS
        pthread
    )
ELSE()
    SET ( LINUX_LIBS )
ENDIF()

SET( VSP_COMMON_LIBRARIES
    cfd_mesh
    xmlvsp
    robust
    sixseries
    util
    util_api
    tritri
    wavedragEL
    stb_image
    ${LINUX_LIBS}
    ${ANGELSCRIPT_LIBRARIES}
        ${LIBXML2_LIBRARIES}
    ${WINSOCK_LIBRARIES}
    ${CMINPACK_LIBRARIES}
        ${LIBIGES_LIBRARIES}
        ${STEPCODE_LIBRARIES}
    ${TRIANGLE_LIBRARIES}
    ${DELABELLA_LIBRARIES}
    ${PINOCCHIO_LIBRARIES}
    ${CLIPPER2_LIBRARIES}
    OpenABF::OpenABF
)

SET( VSP_LIBRARIES_API_FIRST
    geom_api
    geom_core
    ${VSP_COMMON_LIBRARIES}
)

SET( VSP_LIBRARIES_CORE_FIRST
    geom_core
    geom_api
    ${VSP_COMMON_LIBRARIES}
)

SET( VSP_JUST_G_LIBRARIES
    gui_interface_g
    gui_and_draw
    vsp_graphic
    glfont2
    ${EXPRPARSE_LIBRARY}
    cartesian
        fltk::gl
    fltk::images
    ${OPENGL_LIBRARIES}
)

SET( VSP_G_LIBRARIES_API_FIRST
    geom_api_g
    geom_core
    ${VSP_JUST_G_LIBRARIES}
    ${VSP_COMMON_LIBRARIES}
)

SET( VSP_G_LIBRARIES_CORE_FIRST
    geom_core
    geom_api_g
    ${VSP_JUST_G_LIBRARIES}
    ${VSP_COMMON_LIBRARIES}
)

set(IS_NUMPY_FOUND FALSE)


IF( VSP_COPY_API )
    ADD_CUSTOM_TARGET( copy_api ALL
        COMMENT "Copying API files."
    )

    SET( VSP_API_DIR ${CMAKE_BINARY_DIR}/api )
    SET( VSP_LIB )
    FOREACH( T IN ITEMS ${VSP_LIBRARIES_API_FIRST} )
        string( COMPARE EQUAL "${T}" "OpenABF::OpenABF" isOpenABF )
        string( COMPARE EQUAL "${T}" "pthread" ispthread )

        if ( isOpenABF )
            # Header only, do nothing.
        ELSEIF( ispthread )
            # System library.  Do nothing.
        ELSEIF( TARGET ${T} )
            GET_TARGET_PROPERTY( T_PATH ${T} BINARY_DIR )
            SET( T_FILE ${T_PATH}/lib${T}.a )

            GET_FILENAME_COMPONENT( T_FNAME ${T_FILE} NAME )

            ADD_CUSTOM_COMMAND( TARGET copy_api POST_BUILD
                COMMAND ${CMAKE_COMMAND} -E copy
                ${T_FILE}
                ${VSP_API_DIR}/lib/${T_FNAME}
            )

            ADD_DEPENDENCIES( copy_api ${T} )

            LIST( APPEND VSP_LIB ${VSP_API_DIR}/lib/lib${T}.a )
        ELSE()
            GET_FILENAME_COMPONENT( T_FNAME ${T} NAME )

            ADD_CUSTOM_COMMAND( TARGET copy_api POST_BUILD
                COMMAND ${CMAKE_COMMAND} -E copy
                ${T}
                ${VSP_API_DIR}/lib/${T_FNAME}
            )

            LIST( APPEND VSP_LIB ${VSP_API_DIR}/lib/${T_FNAME} )
        ENDIF()
    ENDFOREACH()

    STRING( REPLACE ";" "\n" VSP_LIB_SPLIT "${VSP_LIB}" )
    STRING( APPEND VSP_LIB_SPLIT "\n" )

    FILE( GENERATE OUTPUT ${VSP_API_DIR}/liblist.txt CONTENT "${VSP_LIB_SPLIT}" )

    FILE( GLOB API_INCLUDES
        ${GEOM_API_INCLUDE_DIR}/*.h
        ${UTIL_API_INCLUDE_DIR}/*.h
    )

    FOREACH( H IN ITEMS ${API_INCLUDES} )
        GET_FILENAME_COMPONENT( H_FNAME  ${H} NAME )

        ADD_CUSTOM_COMMAND( TARGET copy_api POST_BUILD
                COMMAND ${CMAKE_COMMAND} -E copy
                ${H}
                ${VSP_API_DIR}/include/${H_FNAME}
        )
    ENDFOREACH()
ENDIF()

IF( NOT VSP_NO_VSPAERO )
    ADD_SUBDIRECTORY( vsp_aero )
ENDIF()

# In-browser engine (web/wasm): only when building with Emscripten. After vsp_aero, whose
# programs it builds for the page to run.
IF( EMSCRIPTEN )
    ADD_SUBDIRECTORY( ${PROJECT_SOURCE_DIR}/../web/wasm/engine ${CMAKE_BINARY_DIR}/wasm_engine )
ENDIF()

# INCLUDE( IdentifyLibs )  # Debugging to confirm which libraries are set.
