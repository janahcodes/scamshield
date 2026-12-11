# ------------------------------------------------------------ sandbox
# Scale on "links waiting per running browser" (SQS backlog / task count),
# the metric AWS recommends for queue workers. Raw queue length alone would
# keep adding tasks even when the ones running are keeping up.
resource "aws_appautoscaling_target" "sandbox" {
  service_namespace  = "ecs"
  resource_id        = "service/${aws_ecs_cluster.main.name}/${aws_ecs_service.sandbox.name}"
  scalable_dimension = "ecs:service:DesiredCount"
  min_capacity       = 1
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
