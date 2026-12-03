# Security Policy

## Supported versions

Security fixes are made on the `main` branch and shipped with the next version. Older versions do not get fixes, so please update to the latest version before reporting.

## Reporting a vulnerability

**Please do not report security problems in public issues, pull requests or discussions.**

Report them privately through GitHub instead:

1. Open the [Security tab](https://github.com/Marcel-Klug/eos-home-assistant-plugin/security) of this repository.
2. Click **Report a vulnerability**.
3. Describe the problem, the affected version and the steps to reproduce it.

We will confirm that we received your report, work on a fix with you, and credit you in the release notes if you wish. Please give us reasonable time to release a fix before you disclose the problem publicly.

## Scope

In scope is the code in this repository, for example:

- handling of your EOS account credentials and access tokens
- communication with the EOS cloud API
- sensitive data written to the Home Assistant log

The EOS cloud backend, the firmware of EOS controllers and modules (including their local web interface), the official EOS app and Home Assistant itself are not part of this repository. 

## How the integration handles your data

- Your EOS account email and password are stored in the Home Assistant config entry, like the credentials of other cloud integrations. Anyone with access to your Home Assistant configuration directory can read them.
- All communication goes to the EOS cloud API over HTTPS. The integration does not connect to devices on your local network.

## Before you post logs

Home Assistant logs from this integration can contain your account email, device IDs and other device details. Remove them before you attach logs to a public issue, and never post passwords, tokens or the content of `.storage` files.
