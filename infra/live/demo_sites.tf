# The fictional test pages (demo-sites/) as a public static website, so the
# demo and the load test have stable targets that are not real scam sites.
resource "aws_s3_bucket" "demo" {
  bucket        = "${local.name}-demo-${local.account_id}"
  force_destroy = true
}

resource "aws_s3_bucket_website_configuration" "demo" {
  bucket = aws_s3_bucket.demo.id
  index_document { suffix = "index.html" }
}

resource "aws_s3_bucket_public_access_block" "demo" {
  bucket                  = aws_s3_bucket.demo.id
  block_public_acls       = true
  ignore_public_acls      = true
  block_public_policy     = false # this one bucket is meant to be public (read-only)
  restrict_public_buckets = false
}

resource "aws_s3_bucket_policy" "demo" {
  bucket = aws_s3_bucket.demo.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = "*"
      Action    = "s3:GetObject"
      Resource  = "${aws_s3_bucket.demo.arn}/*"
    }]
  })
  depends_on = [aws_s3_bucket_public_access_block.demo]
}

resource "aws_s3_object" "demo" {
  for_each     = fileset("${path.module}/../../demo-sites", "*.html")
  bucket       = aws_s3_bucket.demo.id
  key          = each.value
  source       = "${path.module}/../../demo-sites/${each.value}"
  etag         = filemd5("${path.module}/../../demo-sites/${each.value}")
  content_type = "text/html; charset=utf-8"
}
