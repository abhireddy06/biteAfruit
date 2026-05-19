import os

from config import load_app_config

load_app_config()


class InMemoryCursor(list):
    def sort(self, key, direction):
        reverse = direction == -1
        return InMemoryCursor(
            sorted(self, key=lambda item: item.get(key) or "", reverse=reverse)
        )


class InMemoryCollection:
    def __init__(self):
        self.documents = []

    def find_one(self, query):
        return next(
            (document for document in self.documents if self.matches(document, query)),
            None
        )

    def find(self, query=None, projection=None):
        query = query or {}
        results = [
            self.apply_projection(document, projection)
            for document in self.documents
            if self.matches(document, query)
        ]
        return InMemoryCursor(results)

    def update_one(self, query, update, upsert=False):
        document = self.find_one(query)

        if not document and upsert:
            document = query.copy()
            self.documents.append(document)

        if not document:
            return

        if "$set" in update:
            document.update(update["$set"])

        if "$setOnInsert" in update and document == query:
            document.update(update["$setOnInsert"])

    def find_one_and_delete(self, query):
        for index, document in enumerate(self.documents):
            if self.matches(document, query):
                return self.documents.pop(index)

        return None

    @staticmethod
    def matches(document, query):
        return all(document.get(key) == value for key, value in query.items())

    @staticmethod
    def apply_projection(document, projection):
        if not projection:
            return document.copy()

        result = document.copy()

        for key, value in projection.items():
            if value == 0:
                result.pop(key, None)

        return result


try:
    from pymongo import MongoClient

    client = MongoClient(os.getenv('MONGO_URI', 'mongodb://localhost:27017'))
    db = client[os.getenv('DATABASE_NAME', 'bite_a_fruit')]
    orders_collection = db['orders']
    carts_collection = db['carts']
    pending_orders_collection = db['pending_orders']
except ModuleNotFoundError:
    orders_collection = InMemoryCollection()
    carts_collection = InMemoryCollection()
    pending_orders_collection = InMemoryCollection()
