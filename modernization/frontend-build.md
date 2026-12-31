# Building Allmon3’s frontend

Install the Debian `nodejs` and `node-typescript` build dependencies. The supported baseline is TypeScript 4.8 from Debian 12. The Debian 13 compiler is also supported. The compiler, application sources and vendored assets are sufficient to build offline.

- Run `make` to compile `frontend/` with strict TypeScript checks into native ES modules under `web/js/app/`. Use relative imports with a `.js` extension in TypeScript source.
- Run `make test` to compile again, verify the vendor checksums, check the syntax of emitted modules and run the Python unit tests. The Python tests use the same dependencies as the service.
- Run `make install DESTDIR=/path/to/staging` to stage the complete application, or `make -C web install DESTDIR=/path/to/staging` to stage the web root alone. Serve the staged `usr/share/allmon3/` directory for static checks or configure a reverse proxy to exercise the service.
- Run `make clean` to remove generated frontend output.

Both Debian package entry points build the same frontend through the normal Make targets. The release target applies its version substitution before compilation. Installation adds a fingerprint of the emitted JavaScript to both HTML entry URLs. The compiler output also carries the fingerprint on relative module imports so browser caches refresh the dependency graph on a changed build. Entry points and their dependencies use URL paths relative to the application.

Bootstrap, Barlow and their licenses ship with the application. See [the vendor asset inventory](../web/licenses/README.md) for release provenance and checksum verification.

## Optional browser checks

With Playwright (tested with 1.62.1) and Chromium already available, run
`node tests/frontend.cjs` after building. Set `NODE_PATH` to the parent
directory of the Playwright package if installed separately. Set `CHROMIUM`
to use a system executable. The test intercepts HTTP and WebSocket traffic
using the [local fixtures](screens/README.md). It never needs a running
Allmon3 server, a radio or a real password.

Set `FRONTEND_HTML_DIR` to an empty temporary directory to save rendered
pages. Run `java -jar /path/to/vnu.jar --errors-only web/*.html "$FRONTEND_HTML_DIR"/*.html`
with the Nu checker. Browser checks are independent of Debian package builds.
