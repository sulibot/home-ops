# Runbooks

Operational procedures for the home-ops cluster.

## Platform

- [Talos cluster operations](talos-cluster-operations.md)
- [Home LAN segmentation and Wi-Fi operations](home-lan-segmentation-and-wifi-operations.md)
- [Cloudflare Application Security mTLS](cloudflare-application-mtls.md)

## Applications

- [GitHub Actions runner observability](actions-runner-observability.md)
- [Home Assistant operations](home-assistant-operations.md)
- [Baserow/n8n auth operations](baserow-n8n-auth-operations.md)
- [Kanidm user onboarding](kanidm-user-onboarding.md)
- [Onward design review site](design-review-site.md)
- [Sockt web app (sockt.app)](sockt-web.md)

## Storage, Ceph, Proxmox, and Kubernetes IO

Use [Observability, Monitoring, and Incident Reporting](../observability-monitoring-and-incident-reporting.md) as the cross-layer model for these runbooks.

- [Offsite backup monitoring and response](offsite-backup-monitoring.md)

- [Ceph recovery is too slow](ceph-recovery-too-slow.md)
- [Which VM is causing RBD IO?](which-vm-is-causing-rbd-io.md)
- [Which Kubernetes pod is causing VM disk IO?](which-kubernetes-pod-is-causing-vm-disk-io.md)
- [OSD slow ops during recovery](osd-slow-ops-during-recovery.md)
- [Ceph MDS crash](ceph-mds-crash.md)
- [Safe shutdown of a Proxmox node during Ceph recovery](safe-shutdown-proxmox-node-during-ceph-recovery.md)
- [BIOS/hardware maintenance readiness check](bios-hardware-maintenance-readiness-check.md)
- [Incident report template](incident-report-template.md)
