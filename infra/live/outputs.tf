output "app_url" {
  value = local.public_url
}

output "wall_url" {
  value = "${local.public_url}/wall"
}

output "demo_site_url" {
  value = "http://${aws_s3_bucket_website_configuration.demo.website_endpoint}"
}

output "dashboard_url" {
  value = "https://${var.region}.console.aws.amazon.com/cloudwatch/home?region=${var.region}#dashboards/dashboard/${aws_cloudwatch_dashboard.main.dashboard_name}"
}

output "ecr_repositories" {
  value = { for k, v in aws_ecr_repository.svc : k => v.repository_url }
}

output "cluster" {
  value = aws_ecs_cluster.main.name
}

output "loadtest_secret_id" {
  value = aws_secretsmanager_secret.loadtest.id
}

output "sandbox_subnets" {
  value = aws_subnet.sandbox[*].id
}

output "sandbox_security_group" {
  value = aws_security_group.sandbox.id
}
