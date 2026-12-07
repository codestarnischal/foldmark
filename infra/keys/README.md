# Release verification key

The `deploy` workflow verifies every image against `infra/keys/image-signing.pub` before it plans
a deployment. It stops with an error until that file is committed. The file is the **public** half
of the KMS key that signs release images. That key is ECDSA P-256, created in the staging account
by `modules/ci` when `enable_release = true`. The private half never leaves KMS. Committing the
public key lets anyone check a signature, and lets no one make one.

## Export it once, after the first staging apply (docs/CLOUD.md, step C2)

Use a staging-account session that may call `kms:GetPublicKey` on the key, for example the
operator's administrator session. The key's ARN is `terraform output ci_roles` → `image_signing`.

```bash
cosign public-key --key "awskms:///<image signing key ARN>" > infra/keys/image-signing.pub
cosign version                       # v2.6.6, the version the workflows pin
cat infra/keys/image-signing.pub     # a PEM "PUBLIC KEY" block; nothing secret
```

Commit the file on a branch and merge it through a reviewed pull request.

## When the key changes

A new signing key needs four changes in one reviewed pull request:

1. The new public key in this file.
2. The new `IMAGE_SIGNING_KEY_ARN` repository variable.
3. A release of the image that is currently running, signed with the new key.

   This is needed because the deploy workflow checks every image against this single file. Once
   the file changes, images signed by the old key no longer verify, and that includes the image
   you would roll back to.
4. A note in `docs/BUILD_STATUS.md` with the date and the reason.

Schedule the old key for deletion only after no deployed or rollback image depends on it.
