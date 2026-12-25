#!/bin/bash
# The usual update, short enough to type on a phone:  cd urban*;git pull;./go
exec "$(dirname "$0")/update.sh" DAILY_DIGEST=08:00
