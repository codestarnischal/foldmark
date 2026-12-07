output "arns" {
  description = "Symmetric key ARNs by purpose: logs, storage, database, audit, tokens, secrets."
  value       = { for purpose, key in aws_kms_key.symmetric : purpose => key.arn }
}

output "signing_key_arn" {
  description = "ML-DSA-65 signing key."
  value       = aws_kms_key.signing.arn
}
