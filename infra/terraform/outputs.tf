output "namespace" {
  description = "Provisioned Kubernetes namespace for Aegis Protocol."
  value       = kubernetes_namespace_v1.aegis.metadata[0].name
}

output "service_name" {
  description = "ClusterIP service exposing Project Aegis API."
  value       = kubernetes_service_v1.aegis_api.metadata[0].name
}

output "metrics_endpoint_path" {
  description = "Prometheus scrape endpoint path exposed by pods."
  value       = "/metrics"
}
