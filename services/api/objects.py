"""CRUD adapters; generated reports preserve their simulation payloads."""
from flask import Blueprint, request, jsonify
from quanterm.storage.objects import ObjectStore


def object_routes(store, research_jobs, paper_jobs):
    api=Blueprint('objects',__name__)
    objects=ObjectStore(store)

    @api.errorhandler(ValueError)
    def invalid(exc):return jsonify(error=str(exc)),400

    @api.errorhandler(KeyError)
    def missing(exc):return jsonify(error='object not found'),404

    def mutate(kind,key):
        jobs = research_jobs if kind=='reports' else paper_jobs if kind=='paper-runs' else None
        job = jobs.get(key) if jobs else None
        if job and job['status'] not in ('succeeded','failed'):
            return jsonify(error='wait for the job to finish before editing its report'),409
        if request.method=='DELETE':
            result=objects.delete(kind,key)
            if kind=='reports':research_jobs.forget(key)
            if kind=='paper-runs':paper_jobs.forget(key)
            return jsonify(result)
        result=objects.update(kind,key,request.get_json())
        if kind=='reports':research_jobs.forget(key)
        if kind=='paper-runs':paper_jobs.forget(key)
        return jsonify(result)

    @api.route('/v1/strategies/<key>',methods=['PATCH','PUT','DELETE'])
    def strategy(key):return mutate('strategies',key)

    @api.route('/v1/datasets/<key>',methods=['PATCH','PUT','DELETE'])
    def dataset(key):return mutate('datasets',key)

    @api.route('/v1/portfolio-books/<key>',methods=['PATCH','PUT','DELETE'])
    def paper_book(key):return mutate('portfolio-books',key)

    @api.route('/v1/books/<kind>/<key>',methods=['PATCH','PUT','DELETE'])
    def book(kind,key):
        if kind not in ('portfolios','orderbooks'):raise ValueError('unknown book kind')
        return mutate(kind,key)

    @api.route('/v1/runs/<key>',methods=['PATCH','PUT','DELETE'])
    def run(key):return mutate('reports',key)

    @api.route('/v1/paper-runs/<key>',methods=['PATCH','PUT','DELETE'])
    def paper_run(key):return mutate('paper-runs',key)

    return api
