"""PBW-04 / BW-3: Tests for topic extraction, blog type classification, slug generation, and stack extraction."""

from kai.blog.scope import classify_blog_type, clean_topic, extract_stack, scope_blog, slugify


def test_clean_topic():
    assert clean_topic("Write a technical blog on Kafka rebalancing protocols") == "Kafka rebalancing protocols"
    assert clean_topic("Please write an article about Raft consensus algorithm") == "Raft consensus algorithm"
    assert clean_topic("draft a deep dive on Postgres indexing") == "Postgres indexing"
    assert clean_topic("Kafka rebalancing সম্পর্কে একটি ব্লগ লেখো") == "Kafka rebalancing"


def test_slugify():
    assert slugify("Kafka Rebalancing Protocols!") == "kafka-rebalancing-protocols"
    assert slugify("Postgres 16: B-Tree Indexing") == "postgres-16-b-tree-indexing"
    assert slugify("   Go Concurrency Patterns   ") == "go-concurrency-patterns"


def test_classify_blog_type():
    assert classify_blog_type("Step by step tutorial on building microservices") == "tutorial"
    assert classify_blog_type("Under the hood of Linux epoll and async IO") == "deep_dive"
    assert classify_blog_type("High scale system architecture of Netflix video streaming") == "architecture"
    assert classify_blog_type("Postmortem of the Crowdstrike kernel outage") == "postmortem"
    assert classify_blog_type("Kafka vs RabbitMQ benchmark comparison") == "benchmark"


def test_extract_stack():
    assert "Kafka" in extract_stack("Kafka rebalancing with Java")
    assert "Java" in extract_stack("Kafka rebalancing with Java")
    assert "Python" in extract_stack("Async IO in Python with FastAPI")
    assert "Go" in extract_stack("Building Raft in Go")


def test_scope_blog_end_to_end():
    scope = scope_blog("Write a deep dive technical blog on Kafka rebalancing protocols with Java")
    assert scope.topic == "Kafka rebalancing protocols with Java"
    assert "kafka" in scope.slug
    assert scope.blog_type == "deep_dive"
    assert "Kafka" in scope.stack
    assert "Java" in scope.stack
    assert scope.audience == "engineers"
