# Third-party notices

The RAG integration architecture was informed by the open-source
[`Local-RAG-system`](https://github.com/aimlwithbobbybalyan/Local-RAG-system)
project by Bobby Balyan. That project is distributed under the MIT License.

No source file from the reference Flask application was copied wholesale. Its
document-loading, persistent-vector-search, BM25, Ollama, and citation concepts
were reimplemented to fit ECHONIX AI's existing FastAPI, Celery,
SQLAlchemy, and HTML/CSS/JavaScript architecture.
