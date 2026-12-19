# One resource that stays as it is, and the outputs stage2 changes.
resource "terraform_data" "kept" {
  input = "unchanged"
}

output "kept" {
  value = "same"
}

output "changed" {
  value = "old"
}

output "removed" {
  value = "gone"
}
