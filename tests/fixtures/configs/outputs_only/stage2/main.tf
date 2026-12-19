# The resource as stage1 left it, so only the outputs change: one is
# updated, one added and one removed, and one stays the same.
resource "terraform_data" "kept" {
  input = "unchanged"
}

output "kept" {
  value = "same"
}

output "changed" {
  value = "new"
}

output "added" {
  value = "here"
}
