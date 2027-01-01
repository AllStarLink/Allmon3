# Bundled assets

Bootstrap CSS and the JavaScript bundle come from the [Bootstrap 5.3.9 release](https://github.com/twbs/bootstrap/releases/tag/v5.3.9). The [published archive](https://registry.npmjs.org/bootstrap/-/bootstrap-5.3.9.tgz) was verified against its registry SHA-512 integrity field. The only changes to the copied files are removal of the source map comments. The bundle includes [Popper 2.11.8](https://github.com/floating-ui/floating-ui/tree/v2.11.8).

The Inter variable WOFF2 files come from the [Fontsource Inter 6.0.2 archive](https://registry.npmjs.org/@fontsource-variable/inter/-/inter-6.0.2.tgz). The archive was verified against its registry SHA-512 integrity field and the fonts were copied verbatim. The CSS retains the package's Unicode ranges and weight axis for both normal and italic faces, with paths adjusted for the web root. The [Inter project](https://github.com/rsms/inter) publishes the font under the SIL Open Font License.

The header uses AllStarLink’s own logo from `ASL-Website/public/assets/images/logo-dark.png`, copied unchanged to `img/asl-banner-logo-dark.png`.

Check the vendored files and license texts from the repository root with `cd web && sha256sum --check licenses/SHA256SUMS`.
