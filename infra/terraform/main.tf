resource "kubernetes_namespace_v1" "aegis" {
  metadata {
    name = var.namespace
    labels = {
      "app.kubernetes.io/part-of" = "aegis-protocol"
    }
  }
}

resource "kubernetes_config_map_v1" "aegis_config" {
  metadata {
    name      = "aegis-api-config"
    namespace = kubernetes_namespace_v1.aegis.metadata[0].name
  }

  data = {
    ENVIRONMENT           = "production"
    PORT                  = "8000"
    LOG_LEVEL             = "INFO"
    ALLOWED_ORIGIN        = "https://aegis-protocol-110.pages.dev"
    AGENT_REACH_ENABLED   = "true"
    RSS_INGESTION_ENABLED = "false"
    SQLITE_DB_PATH        = "/tmp/aegis_local.db"
  }
}

resource "kubernetes_deployment_v1" "aegis_api" {
  metadata {
    name      = "aegis-api"
    namespace = kubernetes_namespace_v1.aegis.metadata[0].name
    labels = {
      app = "aegis-api"
    }
  }

  spec {
    replicas = var.min_replicas

    selector {
      match_labels = {
        app = "aegis-api"
      }
    }

    template {
      metadata {
        labels = {
          app = "aegis-api"
        }
        annotations = {
          "prometheus.io/scrape" = "true"
          "prometheus.io/path"   = "/metrics"
          "prometheus.io/port"   = "8000"
        }
      }

      spec {
        security_context {
          run_as_non_root = true
          run_as_user     = 1000
          fs_group        = 1000
        }

        container {
          name  = "aegis-api"
          image = var.container_image

          port {
            name           = "http"
            container_port = 8000
          }

          env_from {
            config_map_ref {
              name = kubernetes_config_map_v1.aegis_config.metadata[0].name
            }
          }

          env_from {
            secret_ref {
              name     = "aegis-api-secrets"
              optional = true
            }
          }

          security_context {
            allow_privilege_escalation = false
            capabilities {
              drop = ["ALL"]
            }
          }

          resources {
            requests = {
              cpu    = "250m"
              memory = "512Mi"
            }
            limits = {
              cpu    = "1000m"
              memory = "1Gi"
            }
          }

          liveness_probe {
            http_get {
              path = "/api/healthz"
              port = "http"
            }
            initial_delay_seconds = 15
            period_seconds        = 20
          }

          readiness_probe {
            http_get {
              path = "/api/readyz"
              port = "http"
            }
            initial_delay_seconds = 5
            period_seconds        = 10
          }
        }
      }
    }
  }
}

resource "kubernetes_service_v1" "aegis_api" {
  metadata {
    name      = "aegis-api"
    namespace = kubernetes_namespace_v1.aegis.metadata[0].name
  }

  spec {
    type = "ClusterIP"
    selector = {
      app = "aegis-api"
    }
    port {
      name        = "http"
      port        = 80
      target_port = 8000
    }
  }
}

resource "kubernetes_horizontal_pod_autoscaler_v2" "aegis_hpa" {
  metadata {
    name      = "aegis-api-hpa"
    namespace = kubernetes_namespace_v1.aegis.metadata[0].name
  }

  spec {
    min_replicas = var.min_replicas
    max_replicas = var.max_replicas

    scale_target_ref {
      api_version = "apps/v1"
      kind        = "Deployment"
      name        = kubernetes_deployment_v1.aegis_api.metadata[0].name
    }

    metric {
      type = "Resource"
      resource {
        name = "cpu"
        target {
          type                = "Utilization"
          average_utilization = 70
        }
      }
    }
  }
}

resource "kubernetes_pod_disruption_budget_v1" "aegis_pdb" {
  metadata {
    name      = "aegis-api-pdb"
    namespace = kubernetes_namespace_v1.aegis.metadata[0].name
  }

  spec {
    min_available = 1
    selector {
      match_labels = {
        app = "aegis-api"
      }
    }
  }
}
