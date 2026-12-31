# Bundled assets

Bootstrap CSS and the JavaScript bundle come from the [Bootstrap 5.3.9 release](https://github.com/twbs/bootstrap/releases/tag/v5.3.9). The [published archive](https://registry.npmjs.org/bootstrap/-/bootstrap-5.3.9.tgz) was verified against its registry SHA-512 integrity field. The only changes to the copied files are removal of the source map comments. The bundle includes [Popper 2.11.8](https://github.com/floating-ui/floating-ui/tree/v2.11.8).

The Latin normal Barlow WOFF2 files at weights 400, 500, 600 and 700 come from the [Fontsource Barlow 6.0.2 archive](https://registry.npmjs.org/@fontsource/barlow/-/barlow-6.0.2.tgz). The archive was verified against its registry SHA-512 integrity field and the fonts were copied verbatim. The [Barlow project](https://github.com/jpt/barlow) publishes the font under the SIL Open Font License.

The header uses AllStarLink’s own logo from `ASL-Website/public/assets/images/logo-dark.png`, copied unchanged to `img/asl-banner-logo-dark.png`.

Check the vendored files and license texts from the repository root with `cd web && sha256sum --check licenses/SHA256SUMS`.
