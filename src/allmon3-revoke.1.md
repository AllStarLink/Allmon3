% allmon3-revoke(1) allmon3-revoke @@HEAD-DEVELOP@@

# NAME

allmon3-revoke - Revoke Allmon3 sessions and remembered credentials

# SYNOPSIS

**allmon3-revoke** {**local** | **pam**} *username*

**allmon3-revoke** --all

# DESCRIPTION

Run as the Allmon3 service account. For example, use
`sudo -u allmon3 allmon3-revoke pam operator` after changing an external
password when the identity provider does not notify Allmon3.

The username and provider identify the credentials to revoke. Use the
canonical system username for PAM accounts. Use --all to revoke credentials
for every account before rolling back the service.

Revocation invalidates existing sessions and remembered credentials. The
account can sign in again if current authentication policy allows it.

# FILES

*/var/lib/allmon3/remember.sqlite3*
: Service-private credential store.
