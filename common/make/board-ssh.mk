# common/make/board-ssh.mk — install a program on the running board over SSH.
#
#   $(call BOARD_INSTALL,<board>,<local file>,<program name>,<shell commands before>,<shell commands after>)
#
# <board> is an IPv4 address, a host name or an IPv6 address with its interface
# (fe80::1%eth0). The file goes through the SSH connection itself: Dropbear on
# the board has no SFTP server, which a current scp needs. It is first written
# to /tmp and then moved, because a running program cannot be overwritten.
#
# BatchMode: a missing SSH key is reported at once instead of asking for a
# password, which nobody can answer when the command runs in the background.

BOARD_SSH = ssh -o LogLevel=ERROR -o BatchMode=yes -o ConnectTimeout=10 -o StrictHostKeyChecking=accept-new

define BOARD_INSTALL
@test -n '$(1)' || { echo "Error: the address of the board is missing; see 'make help'" >&2; exit 1; }
@echo "Copying $(3) to $(1)..."
@$(BOARD_SSH) 'root@$(1)' 'cat > /tmp/$(3) && chmod +x /tmp/$(3)' < $(2)
@echo "Restarting $(3)..."
@$(BOARD_SSH) 'root@$(1)' '$(4); mv /tmp/$(3) /usr/bin/$(3) && $(5)'
@echo "Done: the new $(3) runs on the board."
endef
