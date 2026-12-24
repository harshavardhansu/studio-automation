# One Vault on this host. It can only be reached inside the network "inside" of compose.yaml, therefore without TLS.
# For several hosts use a Vault of its own, with TLS, and set STUDIO_VAULT_ADDRESS to it.
storage "raft" {
  path    = "/vault/file"
  node_id = "vault-1"
}

listener "tcp" {
  address     = "0.0.0.0:8200"
  tls_disable = true
}

api_addr      = "http://vault:8200"
cluster_addr  = "http://vault:8201"
disable_mlock = true
ui            = false

# With a key service of your provider, Vault opens itself after a restart. Example:
# seal "awskms" { region = "eu-central-1", kms_key_id = "..." }
