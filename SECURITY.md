# Reporting a security issue

Use [GitHub private vulnerability reporting](https://github.com/bearea/Glean/security/advisories/new) for security or privacy issues in this repository. Reports in English and Chinese are welcome. Avoid public issues, pull requests and discussion threads for sensitive details.

Include the release or commit, installation method, affected workflow, expected behavior, actual result and a minimal example using fictional data. Omit credentials, account cookies, screenshots of personal notes, live share links, signed media links, provider replies and real voice samples.

Security fixes target the current main branch and the latest published release. This project has no guaranteed response time. Coordinate disclosure with the maintainer while a report is under review.

## If data might be exposed

- Restrict access to the affected instance. Revoke exposed Glean access keys and active share links.
- Revoke affected provider credentials with the provider. Removing a saved key in the app alone cannot invalidate a key someone else has copied.
- Treat the library, backups, CLI credential files and unsynced browser audio as private. Keep logs free of secrets and token-bearing URLs.
- Read the [deployment guidance](docs/operations.md) and [provider data flows](docs/providers.md) before enabling remote access or voice features.

## 安全与隐私反馈

请通过 [GitHub 私密安全报告](https://github.com/bearea/Glean/security/advisories/new) 提交问题。请提供版本、部署方式、受影响功能和用虚构数据复现的步骤。请勿公开真实录音、声纹、访问链接、Cookie 或密钥。凭据外泄时，请同时在对应服务商处撤销受影响的凭据。

## Dependency review for 0.1.0 and 0.1.1

The Python lockfile includes Pillow 13.0.0. The [Pillow ImageMath advisory](https://github.com/advisories/GHSA-rr9w-vmjp-9cg9) was still flagged in the release audit. Glean does not use ImageMath expressions. It limits document decoding to JPEG, PNG, WebP and GIF in a [shared image reader](server/glean/document_images.py). The application also rejects animated uploads. The upstream finding remains open in the release audit. Recheck this advisory when upgrading Pillow or adding image processing.
