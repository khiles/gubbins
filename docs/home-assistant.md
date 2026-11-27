# Home Assistant announcements

Home Assistant gets its own SSH key that can send Gubbins a message and nothing else.

These steps have not yet been run against a real Home Assistant.

Replace `192.168.1.1` with your gateway's address throughout.

## 1. Make a key (Home Assistant terminal)

```sh
mkdir -p /config/.ssh
ssh-keygen -t ed25519 -N "" -C home-assistant -f /config/.ssh/gubbins
cat /config/.ssh/gubbins.pub
```

Copy the line it prints. Anyone with the private key can send messages, and it will be in your Home Assistant backups.

## 2. Allow it (gateway)

```sh
python3 /data/lcdpet/lcdpet.py allow-key "PASTE THE LINE HERE"
```

This adds the key to `/root/.ssh/authorized_keys` with `restrict` and a forced command.

## 3. Prove it's locked down (Home Assistant terminal)

This asks for `id`, which should **not** run:

```sh
echo HELLO | ssh -i /config/.ssh/gubbins -o UserKnownHostsFile=/config/.ssh/known_hosts -o StrictHostKeyChecking=accept-new root@192.168.1.1 id
```

Good: it prints `Sent.` and Gubbins says hello. Bad: it prints `uid=0`. In that case, delete the `gubbins-messages` line from `/root/.ssh/authorized_keys` and stop.

## 4. Add the action

Copy [`ha/gubbins.sh`](../ha/gubbins.sh) to `/config/gubbins.sh`, then add to `configuration.yaml`:

```yaml
shell_command:
  gubbins_say: 'sh /config/gubbins.sh 192.168.1.1 "{{ message }}"'
```

Restart Home Assistant.

## 5. Use it in an automation

```yaml
action: shell_command.gubbins_say
data:
  message: "DOORBELL!"
```

Up to 14 characters show at once; longer messages scroll. Avoid double quotes inside a message.

If it stops working after a gateway firmware update, repeat step 2.
