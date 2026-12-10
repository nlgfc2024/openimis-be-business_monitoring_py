from setuptools import find_packages, setup

setup(
    name="openimis-be-business_monitoring",
    version="0.1.0",
    description="Business Monitoring for openIMIS Training deployments",
    license="AGPL-3.0-only",
    packages=find_packages(),
    install_requires=[
        "openimis-be-core",
        "openimis-be-social_protection",
        "openimis-be-project_social_protection",
    ],
)
