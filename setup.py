import os
import sys
import warnings

import setuptools
from setuptools import Extension
from setuptools.command.build_ext import build_ext


class OptionalBuildExt(build_ext):
    """Build the optional C11 native accelerator; fall back cleanly to pure Python on error."""

    def build_extensions(self):
        ct = self.compiler.compiler_type
        for ext in self.extensions:
            if ct == "msvc":
                ext.extra_compile_args = ["/O2"]
            else:
                ext.extra_compile_args = ["-O3", "-fno-math-errno", "-fno-trapping-math"]
        super().build_extensions()

    def build_extension(self, ext):
        try:
            super().build_extension(ext)
        except Exception as exc:
            warnings.warn(
                f"Could not compile optional native C11 extension '{ext.name}' ({exc}); "
                "falling back to pure-Python backend.",
                RuntimeWarning,
            )


with open("README.md", "r", encoding="utf-8") as fh:
    long_description = fh.read()

ext_modules = []
if os.environ.get("GERBER_RENDERER_PURE_PYTHON", "").lower() not in ("1", "true", "yes"):
    ext_modules.append(
        Extension(
            "gerber_renderer._fast",
            sources=["gerber_renderer/_fast.c"],
            depends=[
                "gerber_renderer/_fast_core.h",
                "gerber_renderer/_fast_gerber.h",
                "gerber_renderer/_fast_excellon.h",
                "gerber_renderer/_fast_svg.h",
                "gerber_renderer/_fast3d.h",
            ],
            optional=True,
        )
    )

setuptools.setup(
    name="gerber_renderer",
    version="2.0.0",
    author="Patrick Ogden",
    author_email="plogden2@gmail.com",
    description="Ultra-fast, Ucamco-spec-accurate Gerber (RS-274X / X2 / X3) and Excellon SVG/PDF renderer",
    long_description=long_description,
    long_description_content_type="text/markdown",
    url="https://github.com/plogden2/gerber_renderer",
    packages=setuptools.find_packages(exclude=["tests", "tests.*"]),
    package_data={"gerber_renderer": ["*.h", "*.c"]},
    ext_modules=ext_modules,
    cmdclass={"build_ext": OptionalBuildExt},
    classifiers=[
        "Programming Language :: Python :: 3",
        "Programming Language :: C",
        "License :: OSI Approved :: MIT License",
        "Operating System :: OS Independent",
        "Topic :: Scientific/Engineering :: Electronic Design Automation (EDA)",
    ],
    python_requires=">=3.8",
    install_requires=[
        "reportlab >= 3.5",
    ],
    extras_require={
        "dev": [
            "pytest >= 7.0",
            "pillow >= 9.0",
            "numpy >= 1.24",
            "resvg-py >= 0.6",
        ],
    },
)
