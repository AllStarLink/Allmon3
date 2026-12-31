#!/usr/bin/bash

export DEBIAN_FRONTEND=noninteractive

# install the repo
apt update
apt upgrade -y
apt install -y wget supervisor
wget https://repo.allstarlink.org/public/asl-apt-repos.deb13_all.deb
dpkg -i asl-apt-repos.deb13_all.deb
apt update

# install
apt install -y allmon3
install -d -m 0700 -o allmon3 -g allmon3 /var/lib/allmon3
