resource "terraform_data" "unchanged" {
  input = "same"
}

# update in place
resource "terraform_data" "updated" {
  input = "v2"
}

# terraform_data.destroyed is gone: delete

# delete then create (-/+)
resource "terraform_data" "replaced" {
  input            = "kept"
  triggers_replace = "r2"
}

# create then delete (+/-)
resource "terraform_data" "replaced_cbd" {
  input            = "kept"
  triggers_replace = "r2"

  lifecycle {
    create_before_destroy = true
  }
}

# no-op carrying a previous_address
moved {
  from = terraform_data.renamed_old
  to   = terraform_data.renamed_new
}

resource "terraform_data" "renamed_new" {
  input = "moved"
}

resource "local_file" "replaced_file" {
  filename = "./replaced.txt"
  content  = "second\n"
}

# create
resource "terraform_data" "created" {
  input = "new"
}

# read, deferred to apply because it depends on a pending change
data "local_file" "read" {
  filename   = "./replaced.txt"
  depends_on = [terraform_data.created]
}
