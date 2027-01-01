# Running under QEMU (sketch)

The supported executable virtual image is the Docker image in
`image/Dockerfile` — it is what CI builds and what the system tests run
against. The same ECU rootfs can be booted as a full VM under QEMU when
you need kernel-level fidelity (e.g. real multicast, VLANs, timing):

1. Export the image rootfs:
   `docker export $(docker create virtual-ecu:latest) > ecu-rootfs.tar`
2. Build a minimal initramfs/disk image from the rootfs with an init
   that configures `eth0` as `172.28.0.10/24` and execs
   `python3 -m ecu.main`.
3. Boot with user-mode or TAP networking, forwarding the ECU ports:

   ```bash
   qemu-system-x86_64 -m 512 -kernel bzImage -initrd ecu-initramfs.cpio.gz \
     -append "console=ttyS0" -nographic \
     -netdev user,id=net0,hostfwd=tcp::13400-:13400,hostfwd=udp::30501-:30501,hostfwd=udp::30490-:30490 \
     -device virtio-net-pci,netdev=net0
   ```

The pytest suite does not care which form the ECU takes: point
`ECU_HOST` at the VM address and the same tests run unchanged.
