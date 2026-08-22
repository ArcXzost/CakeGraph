"""
Laravel indexing: rules, resolvers and extractor.

Deliberately separate from the CakePHP resolvers. The two stacks resolve
structure in opposite directions:

  CakePHP 2 is *convention-driven* -- a route is derived from the controller
  name, a table from the model name, associations from $belongsTo arrays.
  You infer the graph from names.

  Laravel is *declaration-driven* -- routes are registered explicitly, the
  container is asked for dependencies by class name, tables are named in
  $table or a constants class. You read the graph off the declarations.

Sharing one resolver between them produces garbage, which is what happened
when app/laravel was indexed with CakePHP conventions.
"""
