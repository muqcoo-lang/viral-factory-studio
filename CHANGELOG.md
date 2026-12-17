# Changelog

## 7.0.0 source preview

- Consolidated the Studio UI, Python API, queue and Windows project sources.
- Restored omitted queue, role routing and setup components from the supplied 7.0 distribution.
- Replaced user-specific development paths with runtime settings. Reduced sensitive detail in API validation responses and logs.
- Fixed dialogue timing initialization and role selection for trend hooks.
- Added the local SQLite preview, source checks, frontend tests in CI and a Windows build job.
- Excluded local QA evidence and obsolete machine-specific distribution reports. The prior 3.0 SBOM is not a 7.0 inventory.
