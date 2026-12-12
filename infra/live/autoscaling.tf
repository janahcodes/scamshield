# ------------------------------------------------------------ sandbox
# Scale on "links waiting per running browser" (SQS backlog / task count),
# the metric AWS recommends for queue workers. Raw queue length alone would
# keep adding tasks even when the ones running are keeping up.
resource "aws_appautoscaling_target" "sandbox" {
  service_namespace  = "ecs"
  resource_id        = "service/${aws_ecs_cluster.main.name}/${aws_ecs_service.sandbox.name}"
  scalable_dimension = "ecs:service:DesiredCount"
  min_capacity       = var.sandbox_min_tasks
  max_capacity       = var.sandbox_max_tasks
}

resource "aws_appautoscaling_policy" "sandbox_backlog" {
  name               = "backlog-per-task"
  policy_type        = "TargetTrackingScaling"
  service_namespace  = aws_appautoscaling_target.sandbox.service_namespace
  resource_id        = aws_appautoscaling_target.sandbox.resource_id
  scalable_dimension = aws_appautoscaling_target.sandbox.scalable_dimension

  target_tracking_scaling_policy_configuration {
    target_value       = var.sandbox_backlog_per_task
    scale_out_cooldown = 30
    scale_in_cooldown  = 120 # scale in slowly: tasks take ~30 s to start

    customized_metric_specification {
      metrics {
        id          = "waiting"
        return_data = false
        metric_stat {
          stat = "Sum"
          metric {
            namespace   = "AWS/SQS"
            metric_name = "ApproximateNumberOfMessagesVisible"
            dimensions {
              name  = "QueueName"
              value = aws_sqs_queue.main["detonate"].name
            }
          }
        }
      }
      metrics {
        id          = "tasks"
        return_data = false
        metric_stat {
          stat = "Average"
          metric {
            namespace   = "ECS/ContainerInsights"
            metric_name = "RunningTaskCount"
            dimensions {
              name  = "ClusterName"
              value = aws_ecs_cluster.main.name
            }
            dimensions {
              name  = "ServiceName"
              value = aws_ecs_service.sandbox.name
            }
          }
        }
      }
      metrics {
        id          = "backlog_per_task"
        label       = "Links waiting per sandbox task"
        expression  = "waiting / IF(tasks < 1, 1, tasks)"
        return_data = true
      }
    }
  }
}

# Scale to zero (sandbox_min_tasks = 0). Target tracking multiplies the
# current task count, so on its own it can never go from 0 to 1. The API
# starts the first task the moment a link arrives (ecs:UpdateService); this
# alarm is the backup if that call fails: links waiting and no task running.
resource "aws_appautoscaling_policy" "sandbox_wake" {
  count              = var.sandbox_min_tasks == 0 ? 1 : 0
  name               = "wake-from-zero"
  policy_type        = "StepScaling"
  service_namespace  = aws_appautoscaling_target.sandbox.service_namespace
  resource_id        = aws_appautoscaling_target.sandbox.resource_id
  scalable_dimension = aws_appautoscaling_target.sandbox.scalable_dimension

  step_scaling_policy_configuration {
    adjustment_type         = "ExactCapacity"
    cooldown                = 60
    metric_aggregation_type = "Maximum"
    step_adjustment {
      metric_interval_lower_bound = 0
      scaling_adjustment          = 1
    }
  }
}

resource "aws_cloudwatch_metric_alarm" "sandbox_wake" {
  count               = var.sandbox_min_tasks == 0 ? 1 : 0
  alarm_name          = "${local.name}-sandbox-wake"
  alarm_description   = "Links are waiting and no sandbox task is running: start one"
  comparison_operator = "GreaterThanOrEqualToThreshold"
  threshold           = 1
  evaluation_periods  = 1
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_appautoscaling_policy.sandbox_wake[0].arn]

  metric_query {
    id = "waiting"
    metric {
      namespace   = "AWS/SQS"
      metric_name = "ApproximateNumberOfMessagesVisible"
      dimensions  = { QueueName = aws_sqs_queue.main["detonate"].name }
      period      = 60
      stat        = "Maximum"
    }
  }
  metric_query {
    id = "tasks"
    metric {
      namespace   = "ECS/ContainerInsights"
      metric_name = "RunningTaskCount"
      dimensions  = { ClusterName = aws_ecs_cluster.main.name, ServiceName = aws_ecs_service.sandbox.name }
      period      = 60
      stat        = "Average"
    }
  }
  metric_query {
    id          = "cold"
    label       = "Links waiting with no sandbox running"
    expression  = "IF(waiting > 0 AND FILL(tasks, 0) < 1, 1, 0)"
    return_data = true
  }
}

# ------------------------------------------------------------ verdict
resource "aws_appautoscaling_target" "verdict" {
  service_namespace  = "ecs"
  resource_id        = "service/${aws_ecs_cluster.main.name}/${aws_ecs_service.verdict.name}"
  scalable_dimension = "ecs:service:DesiredCount"
  min_capacity       = 1
  max_capacity       = 3
}

resource "aws_appautoscaling_policy" "verdict_queue" {
  name               = "queue-depth"
  policy_type        = "TargetTrackingScaling"
  service_namespace  = aws_appautoscaling_target.verdict.service_namespace
  resource_id        = aws_appautoscaling_target.verdict.resource_id
  scalable_dimension = aws_appautoscaling_target.verdict.scalable_dimension

  target_tracking_scaling_policy_configuration {
    target_value       = 10
    scale_out_cooldown = 30
    scale_in_cooldown  = 120
    customized_metric_specification {
      metric_name = "ApproximateNumberOfMessagesVisible"
      namespace   = "AWS/SQS"
      statistic   = "Sum"
      dimensions {
        name  = "QueueName"
        value = aws_sqs_queue.main["verdict"].name
      }
    }
  }
}

# ---------------------------------------------------------------- api
resource "aws_appautoscaling_target" "api" {
  service_namespace  = "ecs"
  resource_id        = "service/${aws_ecs_cluster.main.name}/${aws_ecs_service.api.name}"
  scalable_dimension = "ecs:service:DesiredCount"
  min_capacity       = 2
  max_capacity       = 4
}

resource "aws_appautoscaling_policy" "api_cpu" {
  name               = "cpu-50"
  policy_type        = "TargetTrackingScaling"
  service_namespace  = aws_appautoscaling_target.api.service_namespace
  resource_id        = aws_appautoscaling_target.api.resource_id
  scalable_dimension = aws_appautoscaling_target.api.scalable_dimension
  target_tracking_scaling_policy_configuration {
    target_value = 50
    predefined_metric_specification {
      predefined_metric_type = "ECSServiceAverageCPUUtilization"
    }
  }
}
