# ruff: noqa
from distutils.version import LooseVersion
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile

from setuptools import Command
from setuptools import Extension
from setuptools import find_packages
from setuptools import setup
from setuptools.command.build_ext import build_ext


class CMakeExtension(Extension):

    def __init__(self, name, sourcedir=""):
        Extension.__init__(self, name, sources=[])
        self.sourcedir = os.path.abspath(sourcedir)


def _bootstrap_sdk_lib(source_dir: str) -> None:
    """Clone and build libPXREARobotSDK.so into lib/ if not already present.

    Mirrors the logic in setup_ubuntu.sh / setup_orin.sh so that uv sync
    can build this package without a separate manual setup step.
    Requires git, cmake, and a C++ compiler on PATH.
    """
    is_aarch64 = platform.machine() == "aarch64"
    lib_subdir = "lib/aarch64" if is_aarch64 else "lib"
    so_path = os.path.join(source_dir, lib_subdir, "libPXREARobotSDK.so")
    if os.path.exists(so_path):
        return

    inc_subdir = "include/aarch64" if is_aarch64 else "include"
    branch_args = ["-b", "orin"] if is_aarch64 else []
    pcs_url = "https://github.com/XR-Robotics/XRoboToolkit-PC-Service.git"

    print(f"[xrobotoolkit_sdk] libPXREARobotSDK.so not found — bootstrapping from source...")
    with tempfile.TemporaryDirectory() as tmp:
        clone_dest = os.path.join(tmp, "XRoboToolkit-PC-Service")
        subprocess.check_call(["git", "clone", "--depth=1"] + branch_args + [pcs_url, clone_dest])
        sdk_dir = os.path.join(clone_dest, "RoboticsService", "PXREARobotSDK")
        subprocess.check_call(["bash", "build.sh"], cwd=sdk_dir)

        lib_dest = os.path.join(source_dir, lib_subdir)
        inc_dest = os.path.join(source_dir, inc_subdir)
        nlohmann_dest = os.path.join(inc_dest, "nlohmann")
        os.makedirs(lib_dest, exist_ok=True)
        os.makedirs(nlohmann_dest, exist_ok=True)

        shutil.copy(os.path.join(sdk_dir, "build", "libPXREARobotSDK.so"), so_path)
        shutil.copy(
            os.path.join(sdk_dir, "PXREARobotSDK.h"),
            os.path.join(inc_dest, "PXREARobotSDK.h"),
        )
        for fname in ("json.hpp", "json_fwd.hpp"):
            src = os.path.join(sdk_dir, "nlohmann", fname)
            if os.path.exists(src):
                shutil.copy(src, os.path.join(nlohmann_dest, fname))

    print(f"[xrobotoolkit_sdk] Bootstrap complete: {so_path}")


class CMakeBuild(build_ext):

    def run(self):
        try:
            out = subprocess.check_output(["cmake", "--version"])
        except OSError:
            raise RuntimeError("CMake must be installed to build the following extensions: " +
                               ", ".join(e.name for e in self.extensions))

        if platform.system() == "Windows":
            cmake_version = LooseVersion(re.search(r"version\s*([\d.]+)", out.decode()).group(1))
            if cmake_version < "3.1.0":
                raise RuntimeError("CMake >= 3.1.0 is required on Windows")

        for ext in self.extensions:
            self.build_extension(ext)

    def build_extension(self, ext):
        # Bootstrap libPXREARobotSDK.so from source if not present
        if platform.system() != "Windows":
            _bootstrap_sdk_lib(ext.sourcedir)

        extdir = os.path.abspath(os.path.dirname(self.get_ext_fullpath(ext.name)))
        if not extdir.endswith(os.path.sep):
            extdir += os.path.sep

        cmake_args = [
            "-DCMAKE_LIBRARY_OUTPUT_DIRECTORY=" + extdir,
            "-DPYTHON_EXECUTABLE=" + sys.executable,
            "-DCMAKE_BUILD_TYPE=Release",
        ]

        cfg = "Debug" if self.debug else "Release"
        build_args = ["--config", cfg]

        if platform.system() == "Windows":
            cmake_args += ["-DCMAKE_LIBRARY_OUTPUT_DIRECTORY_{}={}".format(cfg.upper(), extdir)]
            if sys.maxsize > 2**32:
                cmake_args += ["-A", "x64"]
            build_args += ["--", "/m"]
        else:
            cmake_args += ["-DCMAKE_BUILD_TYPE=" + cfg]
            build_args += ["--", "-j2"]

        env = os.environ.copy()
        env["CXXFLAGS"] = '{} -DVERSION_INFO=\\"{}\\"'.format(env.get("CXXFLAGS", ""), self.distribution.get_version())
        if not os.path.exists(self.build_temp):
            os.makedirs(self.build_temp)

        subprocess.check_call(["cmake", ext.sourcedir] + cmake_args, cwd=self.build_temp, env=env)
        subprocess.check_call(["cmake", "--build", "."] + build_args, cwd=self.build_temp)

        # Copy libPXREARobotSDK.so next to the extension so $ORIGIN RPATH resolves at runtime
        if platform.system() != "Windows":
            is_aarch64 = platform.machine() == "aarch64"
            lib_subdir = "lib/aarch64" if is_aarch64 else "lib"
            sdk_so = os.path.join(ext.sourcedir, lib_subdir, "libPXREARobotSDK.so")
            if os.path.exists(sdk_so):
                shutil.copy(sdk_so, extdir)


class CleanCommand(Command):
    """Custom clean command to tidy up the project root."""

    user_options = []

    def initialize_options(self):
        pass

    def finalize_options(self):
        pass

    def run(self):
        if os.path.exists("build"):
            print("Removing 'build/' directory")
            shutil.rmtree("build")
        for item in os.listdir("."):
            if item.endswith(".egg-info"):
                print(f"Removing '{item}' directory")
                shutil.rmtree(item)
        for item in os.listdir("."):
            if item.endswith(".eggs"):
                print(f"Removing '{item}' directory")
                shutil.rmtree(item)
        if os.path.exists("dist"):
            print("Removing 'dist/' directory")
            shutil.rmtree("dist")


class UninstallCommand(Command):
    """Custom command to uninstall the package."""

    user_options = []

    def initialize_options(self):
        pass

    def finalize_options(self):
        pass

    def run(self):
        package_name = self.distribution.get_name()
        print(f"Attempting to uninstall {package_name}...")
        try:
            subprocess.check_call([sys.executable, "-m", "pip", "uninstall", "-y", package_name])
            print(f"{package_name} uninstalled successfully.")
        except subprocess.CalledProcessError as e:
            print(f"Failed to uninstall {package_name}. It may not be installed or pip uninstall failed.")
            print(f"Error: {e}")
        except FileNotFoundError:
            print("pip command not found. Please ensure pip is installed and in your PATH.")


setup(
    name="xrobotoolkit_sdk",
    version="1.0.2",
    author="Zhigen Zhao",
    author_email="zhigen.zhao@bytedance.com",
    description="A Python binding for XRobotoolkit PC Service SDK using pybind11 and CMake",
    long_description="",
    ext_modules=[CMakeExtension("xrobotoolkit_sdk")],
    cmdclass=dict(
        build_ext=CMakeBuild,
        clean=CleanCommand,
        uninstall=UninstallCommand,
    ),
    zip_safe=False,
    python_requires=">=3.10",
    packages=find_packages(),
)
