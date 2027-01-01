The **Make and Publish Pkgs** GitHub Actions workflow builds Debian packages
on GitHub-hosted Ubuntu runners in Bookworm and Trixie containers. Select
`all` to build both releases in parallel. Select `none` as the Aptly stream
to build and download artifacts without publishing. For `devel` or `beta`,
supply an existing GitHub release tag. Publishing starts after all selected
builds succeed.

For a local build, run `./builder/dockerbuild.sh -o bookworm` or select
`trixie`. Packages go into the sibling `_debs` directory by default. Use
`-d DIRECTORY` to choose another destination or `DOCKER=podman` to use Podman.
The build uses a copy of the checkout inside the container.

See [docker](../docker) for running Allmon3 itself in a container.
