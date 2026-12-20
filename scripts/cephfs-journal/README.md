# CephFS config journal checkpoint

On Squid 19.2.4, config rank 0 accumulated thousands of historical
inode versions in its internal stray directories. Ordinary file deletions
then journaled those versions repeatedly. A live MDS journal flush reduced
the history to zero or one version per sampled directory, with the old
CSI snapshots still present. This is a maintenance workaround, not a
change to Ceph's snapshot handling.

Install on each Proxmox host that can run an MDS. The service checks the
local admin sockets at execution time, including after a rank moves. It
only flushes active ranks for the config filesystem. The three-hour
interval matches the VolSync backup cycle. No snapshots are deleted.

```sh
install -m 0755 flush-config-journal.py /usr/local/sbin/
install -m 0644 cephfs-config-journal.{service,timer} /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now cephfs-config-journal.timer
systemctl start cephfs-config-journal.service
journalctl -u cephfs-config-journal.service -n 10
```

Track the rolling daily logical writes in TiB for pool 26 on this cluster:

```promql
increase(ceph_pool_wr_bytes{pool_id="26"}[24h]) / 1024^4
```

Compare with write size (bytes per operation) during active backup cycles:

```promql
rate(ceph_pool_wr_bytes{pool_id="26"}[5m]) / rate(ceph_pool_wr{pool_id="26"}[5m])
```

To stop the workaround, run `systemctl disable --now cephfs-config-journal.timer`
on each host. Reevaluate after a Ceph upgrade. Never reset or truncate a
journal to perform this maintenance.
