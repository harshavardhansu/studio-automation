# What the platform may do in Vault: credential values for tenants, nothing else.
path "studio/data/tenants/*" {
  capabilities = ["create", "update", "read"]
}

path "studio/metadata/tenants/*" {
  capabilities = ["read", "delete"]
}
