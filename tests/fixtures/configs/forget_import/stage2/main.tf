# forget: removed from state, not destroyed
removed {
  from = terraform_data.forgotten

  lifecycle {
    destroy = false
  }
}

# import that matches its config: a no-op carrying `importing`
import {
  to = random_id.imported
  id = "p-9hUg"
}

resource "random_id" "imported" {
  byte_length = 4
}

# import whose config differs: keepers force a replace of what is imported
import {
  to = random_id.imported_replaced
  id = "AAAAAAAA"
}

resource "random_id" "imported_replaced" {
  byte_length = 6

  keepers = {
    k = "v"
  }
}
