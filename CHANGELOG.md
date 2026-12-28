# Changelog

## v0.12.2 — 2026-12-28

### Tests
- read the whole pinned version of a manifest (#24) (#86)

## v0.12.1 — 2026-12-28

### Bug Fixes
- **oauth:** say when an access or a sign-in ended (synapse#287, synapse#291) (#84)

## v0.12.0 — 2026-12-28

### Features
- **tools:** ask for free disk, delete finished files and report low storage (synapse#385) (#81)
- **tools:** run work from a Git repository and ref (synapse#289) (#79)

### Bug Fixes
- **project:** send the .pem files that hold only certificates (synapse#362) (#78)

### Chores
- set the version files to 0.12.0 (#24) (#82)

## v0.11.1 — 2026-12-28

### Features
- **tools:** say what a pending task waits for (synapse#360) (#75)
- **tools:** say when jobs and stages were created, started and finished (synapse#310) (#74)
- **tools:** show machine, time and log of running tasks (synapse#292) (#67)
- **projects:** send any readable folder from the local server (#70)

### Bug Fixes
- **tools:** show the latest install of each tool without who asked (synapse#290) (#66)
- **projects:** treat Windows junctions as links, and pass the tests on Windows (synapse#313) (#72)
- **projects:** leave out the gcloud configuration folder (#69) (#71)
- **oauth:** keep people signed in over a restart and a repeated refresh (#287, #291) (#68)
- **release:** declare the version files a release writes (#24) (#57)

### Performance
- **tools:** download the files of a job concurrently (#61) (#65)
- **cluster:** back off while waiting for work (#60) (#64)
- **tools:** read 32 KiB of an output by default (#59) (#63)
- **tools:** send each result once (#58) (#62)

### Chores
- list the job times in the 0.11.0 changelog
- merge main into release 0.11.0
- set the version files to 0.11.0
- **release:** 0.11.0

## v0.11.0 — 2026-12-28

### Features
- **tools:** say when jobs and stages were created, started and finished (synapse#310) (#74)
- **tools:** show machine, time and log of running tasks (synapse#292) (#67)
- **projects:** send any readable folder from the local server (#70)

### Bug Fixes
- **tools:** show the latest install of each tool without who asked (synapse#290) (#66)
- **projects:** treat Windows junctions as links, and pass the tests on Windows (synapse#313) (#72)
- **projects:** leave out the gcloud configuration folder (#69) (#71)
- **oauth:** keep people signed in over a restart and a repeated refresh (#287, #291) (#68)
- **release:** declare the version files a release writes (#24) (#57)

### Performance
- **tools:** download the files of a job concurrently (#61) (#65)
- **cluster:** back off while waiting for work (#60) (#64)
- **tools:** read 32 KiB of an output by default (#59) (#63)
- **tools:** send each result once (#58) (#62)

## v0.10.0 — 2026-12-28

### Features
- report errors to Sentry, with strict privacy (#52) (#53)
- **skills:** a skill for every task, and docs links (#49, #50) (#51)

## v0.9.0 — 2026-12-28

### Features
- import pipelines with workflows_import (#44)

### Chores
- **platform:** restore platform.toml (#39) (#46)

## v0.8.1 — 2026-12-27

### Bug Fixes
- **project:** leave files with application credentials out (#41) (#42)

### Chores
- set the version files to 0.8.1 (#41) (#45)
- **platform:** remove platform.toml (#39) (#40)

## v0.8.0 — 2026-12-27

### Features
- accept the keys of applications, with their limits and their own history (#15) (#34)
- show machine tools, accept requires and add nodes_install (#35) (#36)

### Bug Fixes
- run commands without an image by default, as before 0.8 (#15) (#37)

## v0.7.0 — 2026-12-27

### Breaking Changes
- name every tool by its object and its action (#31) (#32)

## v0.6.0 — 2026-12-27

### Features
- run a test suite in parallel, with a cache and files between stages (#14) (#29)
- request keys, progress and logs that save context (#13) (#28)

## v0.5.0 — 2026-12-27

### Features
- send project folders, bring files back and cancel jobs (#12) (#17)

## v0.4.2 — 2026-12-27

### Bug Fixes
- name the outputs a task has when one is missing (#21) (#22)

### Chores
- set the version files to 0.4.2 (#24) (#25)
- **release:** bump the plugin and server manifests to 0.4.1
- **release:** 0.4.1

## v0.4.1 — 2026-12-27

### Bug Fixes
- name the outputs a task has when one is missing (#21) (#22)

## v0.4.0 — 2026-12-27

### Breaking Changes
- connect with the dashboard in place of a password page (#11) (#16)
- remove the password commands and methods (#10)

### Features
- hosted server with oauth sign in (#5) (#7)

### Bug Fixes
- **plugin:** remove setup steps, commands and variables from the plugin (#18) (#19)

### Chores
- **release:** 0.3.0

### Reverts
- version 0.3.0, replaced by 0.4.0 (#11)

## v0.2.0 — 2026-12-27

### Features
- drain and revoke machines, read the cluster and manage the password (#4)

## v0.1.0 — 2026-12-27

### Features
- python library and mcp server for synapse clusters (#1)

### Chores
- bootstrap project from action-platform
