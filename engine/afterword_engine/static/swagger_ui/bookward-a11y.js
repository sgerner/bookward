/*
 * Bookward WCAG 2.2 accessibility plugin for Swagger UI (/api/v1/docs).
 * Prevents nested interactive <a href> elements inside button.opblock-summary-control
 * while keeping top-level deepLinking hash navigation active.
 */
(function () {
  window.BookwardSwaggerA11yPlugin = function BookwardSwaggerA11yPlugin() {
    return {
      wrapComponents: {
        OperationSummaryPath: function wrapOperationSummaryPath(Original, system) {
          if (!Original || !system || !system.React) {
            return Original;
          }
          var React = system.React;
          return function AccessibleOperationSummaryPath(props) {
            var nextProps = props;
            if (props && props.operationProps && typeof props.operationProps.set === "function") {
              nextProps = Object.assign({}, props, {
                operationProps: props.operationProps.set("isDeepLinkingEnabled", false),
              });
            }
            return React.createElement(Original, nextProps);
          };
        },
      },
    };
  };
})();
