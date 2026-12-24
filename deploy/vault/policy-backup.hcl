# Only for taking snapshots.
path "sys/storage/raft/snapshot" {
  capabilities = ["read"]
}
