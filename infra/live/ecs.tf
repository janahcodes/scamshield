# ECS on Fargate: AWS runs the machines; each task gets its own micro-VM.
#   api      - always on, behind the load balancer, scales on CPU
#   sandbox  - Fargate Spot (~70% cheaper), scales on queue backlog per task
#   verdict  - small, scales on its queue
# Every task also runs the X-Ray daemon as a sidecar to ship traces.

resource "aws_ecs_cluster" "main" {
  name = local.name
  setting {
    name  = "containerInsights" # per-task CPU/memory and RunningTaskCount for autoscaling
    value = "enabled"
  }
}

resource "aws_ecs_cluster_capacity_providers" "main" {
  cluster_name       = aws_ecs_cluster.main.name
  capacity_providers = ["FARGATE", "FARGATE_SPOT"]
}

resource "aws_cloudwatch_log_group" "svc" {
  for_each          = toset(["api", "sandbox", "verdict"])
  name              = "/${local.name}/${each.key}"
  retention_in_days = 14
}

locals {
  public_url = var.public_url != "" ? var.public_url : "http://${aws_lb.main.dns_name}"

  common_env = {
    AWS_REGION         = var.region
    TRACING            = "xray"
    METRICS_NAMESPACE  = "ScamShield"
    TABLE_NAME         = aws_dynamodb_table.checks.name
    SCREENSHOT_BUCKET  = aws_s3_bucket.screenshots.bucket
    DETONATE_QUEUE_URL = aws_sqs_queue.main["detonate"].url
    VERDICT_QUEUE_URL  = aws_sqs_queue.main["verdict"].url
  }

  service_env = {
    api = {
      PUBLIC_URL    = local.public_url
      DLQ_URLS      = join(",", [for q in aws_sqs_queue.dlq : q.url])
      DEMO_BASE_URL = "http://${aws_s3_bucket_website_configuration.demo.website_endpoint}"
      ECS_CLUSTER   = local.name
      OCR_PROVIDER  = "textract"                             # text in uploaded screenshots
      SANDBOX_WAKE  = var.sandbox_min_tasks == 0 ? "1" : "0" # start a browser when a link arrives
    }
    sandbox = {
      # Read only by the isolation self-test, which expects access to be DENIED.
      TABLE_NAME_FOR_SELFTEST = aws_dynamodb_table.checks.name
    }
    verdict = {
      AI_PROVIDER           = var.ai_provider
      AI_MODEL              = var.ai_model
      AI_PRICE_IN_PER_MTOK  = tostring(var.ai_price_in_per_mtok)
      AI_PRICE_OUT_PER_MTOK = tostring(var.ai_price_out_per_mtok)
      FEED_BUCKET           = aws_s3_bucket.screenshots.bucket # phishing feed saved by the scheduled function
    }
  }

  sizes = {
    api     = { cpu = 512, memory = 1024 }  # image decoding for uploads
    sandbox = { cpu = 1024, memory = 2048 } # Chromium needs room
    verdict = { cpu = 256, memory = 512 }
  }

  heartbeat_check = ["CMD-SHELL", "python3 -c \"import os,time,sys; sys.exit(0 if time.time()-os.path.getmtime('/tmp/heartbeat')<90 else 1)\""]
  health_checks = {
    api     = ["CMD-SHELL", "python -c \"import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=2)\""]
    sandbox = local.heartbeat_check
    verdict = local.heartbeat_check
  }

  xray_sidecar = {
    name              = "xray-daemon"
    image             = "public.ecr.aws/xray/aws-xray-daemon:3.3.14"
    essential         = false
    cpu               = 32
    memoryReservation = 64
    portMappings      = [{ containerPort = 2000, protocol = "udp" }]
    logConfiguration = {
      logDriver = "awslogs"
      options   = { awslogs-group = "/${local.name}/xray", awslogs-region = var.region, awslogs-stream-prefix = "xray", awslogs-create-group = "true" }
    }
  }
}

resource "aws_ecs_task_definition" "svc" {
  for_each                 = local.sizes
  family                   = "${local.name}-${each.key}"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = each.value.cpu
  memory                   = each.value.memory
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.task[each.key].arn
  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = "X86_64"
  }

  volume { name = "tmp" } # task-local scratch space; the root filesystem is read-only

  container_definitions = jsonencode([
    {
      name                   = each.key
      image                  = "${aws_ecr_repository.svc[each.key].repository_url}:${var.image_tag}"
      essential              = true
      readonlyRootFilesystem = true
      mountPoints            = [{ sourceVolume = "tmp", containerPath = "/tmp" }]
      stopTimeout            = each.key == "sandbox" ? 60 : 30 # time to finish the current check
      portMappings           = each.key == "api" ? [{ containerPort = 8000, protocol = "tcp" }] : []
      environment            = [for k, v in merge(local.common_env, local.service_env[each.key]) : { name = k, value = v }]
      secrets                = each.key == "api" ? [{ name = "LOADTEST_TOKEN", valueFrom = aws_secretsmanager_secret.loadtest.arn }] : []
      healthCheck            = { command = local.health_checks[each.key], interval = 30, timeout = 5, retries = 3, startPeriod = 30 }
      linuxParameters        = each.key == "sandbox" ? { initProcessEnabled = true } : null # reaps Chromium's child processes
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          awslogs-group         = aws_cloudwatch_log_group.svc[each.key].name
          awslogs-region        = var.region
          awslogs-stream-prefix = each.key
        }
      }
    },
    local.xray_sidecar,
  ])
}

# ------------------------------------------------------------- services
resource "aws_ecs_service" "api" {
  name                              = "api"
  cluster                           = aws_ecs_cluster.main.id
  task_definition                   = aws_ecs_task_definition.svc["api"].arn
  desired_count                     = 2 # one per availability zone
  launch_type                       = "FARGATE"
  health_check_grace_period_seconds = 30
  enable_execute_command            = false

  network_configuration {
    subnets          = aws_subnet.app[*].id
    security_groups  = [aws_security_group.api.id]
    assign_public_ip = true # no NAT gateway: tasks reach AWS APIs directly
  }
  load_balancer {
    target_group_arn = aws_lb_target_group.api.arn
    container_name   = "api"
    container_port   = 8000
  }
  deployment_circuit_breaker {
    enable   = true
    rollback = true # a deploy whose tasks keep failing health checks rolls back by itself
  }
  lifecycle { ignore_changes = [desired_count] } # owned by autoscaling
  depends_on = [aws_lb_listener.http]
}

resource "aws_ecs_service" "sandbox" {
  name            = "sandbox"
  cluster         = aws_ecs_cluster.main.id
  task_definition = aws_ecs_task_definition.svc["sandbox"].arn
  desired_count   = var.sandbox_min_tasks

  # The first task is regular Fargate so there's always one browser even if
  # Spot capacity is reclaimed; every task above that runs on Spot.
  capacity_provider_strategy {
    capacity_provider = "FARGATE"
    base              = 1
    weight            = 0
  }
  capacity_provider_strategy {
    capacity_provider = "FARGATE_SPOT"
    weight            = 1
  }

  network_configuration {
    subnets          = aws_subnet.sandbox[*].id
    security_groups  = [aws_security_group.sandbox.id]
    assign_public_ip = true
  }
  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }
  lifecycle { ignore_changes = [desired_count] }
  depends_on = [aws_ecs_cluster_capacity_providers.main]
}

resource "aws_ecs_service" "verdict" {
  name            = "verdict"
  cluster         = aws_ecs_cluster.main.id
  task_definition = aws_ecs_task_definition.svc["verdict"].arn
  desired_count   = 1
  launch_type     = "FARGATE"

  network_configuration {
    subnets          = aws_subnet.app[*].id
    security_groups  = [aws_security_group.verdict.id]
    assign_public_ip = true
  }
  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }
  lifecycle { ignore_changes = [desired_count] }
}
