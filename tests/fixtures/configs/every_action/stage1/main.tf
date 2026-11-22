resource "terraform_data" "unchanged" {
  input = "same"
}

resource "terraform_data" "updated" {
  input = "v1"
}

resource "terraform_data" "destroyed" {
  input = "going away"
}

resource "terraform_data" "replaced" {
  input            = "kept"
  triggers_replace = "r1"
}

resource "terraform_data" "replaced_cbd" {
  input            = "kept"
  triggers_replace = "r1"

  lifecycle {
    create_before_destroy = true
  }
}

resource "terraform_data" "renamed_old" {
  input = "moved"
}

resource "local_file" "replaced_file" {
  filename = "./replaced.txt"
  content  = "first\n"
}
