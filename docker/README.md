# Adjust `allmon3.ini`
My asl host lives on 192.168.100.19, so my `allmon3.ini` looks like this:
```
[59913]
host=192.168.100.19
port=5038
user=admin
pass=llcgi
```

# Configure authentication
```
mv users.sample users
docker run -it -v $PWD:/etc/allmon3 allmon3 allmon3-passwd admin
```

The daemon runs as the container's `allmon3` user. Make the mounted
`allmon3.ini` and `users` readable by that UID or GID. Keep their
permissions restricted. This image uses Supervisor. Use local accounts
unless you separately provision the PAM helper and its socket. Plain HTTP
allows local sign-in under the default policy. Remembered sign-in needs an
HTTPS proxy that is configured to supply trusted transport metadata.

# Build images
`docker-compose build`

# Start containers
`docker-compose up`

